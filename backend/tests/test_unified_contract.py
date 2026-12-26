"""Cross-component checks for transaction ownership and authoritative raw evidence."""
from dataclasses import replace
import hashlib

import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion
from ri.app import create_app
from ri.canonical_contract import normalize_graph_payload
from ri.config import init_engine
from ri.live_pipeline import GraphifyExecutionError, LiveGraphifyPipeline
from ri.revalidate import CorpusBindingError, IncompatibleLedgerError

JAN = "2026-01-01T00:00:00+00:00"
FEB = "2026-02-01T00:00:00+00:00"
MAR = "2026-03-01T00:00:00+00:00"


def test_relationship_occurrence_identity_is_stable_when_files_join_and_leave():
    nodes = [{"id": "a", "label": "A", "source_file": "a.py", "file_type": "code"},
             {"id": "b", "label": "B", "source_file": "b.py", "file_type": "code"}]

    def result(*paths):
        edges = [{"source": "a", "target": "b", "relation": "uses", "source_file": path,
                  "source_location": "L12", "confidence": "EXTRACTED"} for path in paths]
        return normalize_graph_payload({"nodes": nodes, "edges": edges, "multigraph": True}).assertions

    only_remote = result("b.py")
    both = result("b.py", "a.py")
    only_anchor = result("a.py")
    assert both["a:uses:b@b.py"] == only_remote["a:uses:b@b.py"]
    assert both["a:uses:b@a.py"] == only_anchor["a:uses:b@a.py"]
    assert only_remote["a:uses:b@b.py"].support_records[0].source_file == "b.py"
    assert only_anchor["a:uses:b@a.py"].support_records[0].source_file == "a.py"


@pytest.mark.parametrize("boundary", ("save_assertions", "upsert", "update_snapshot_lineage", "stage_updates"))
def test_bound_update_rolls_back_all_state_and_lineage(tmp_path, monkeypatch, boundary):
    path = tmp_path / "fault.db"
    engine, ledger, dag = init_engine(path)
    old = Assertion("a", "original", "fixture.py", "component", "exists")
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    engine.bootstrap([old], JAN, binding=pipeline._expected_binding("initial"))
    initial = ledger.get_binding()
    recorded = engine.last_system_time
    edited = replace(old, label="edited", source_locations=("L2",))
    target = dag if boundary == "stage_updates" else ledger
    real = getattr(target, boundary)

    def after_mutation(*args, **kwargs):
        real(*args, **kwargs)
        assert ledger._con.in_transaction
        if boundary in {"update_snapshot_lineage", "stage_updates"}:
            assert ledger.get_binding().snapshot_sequence == 2
        raise RuntimeError("injected bound transaction failure")

    with monkeypatch.context() as injected:
        injected.setattr(target, boundary, after_mutation)
        with pytest.raises(RuntimeError, match="injected bound"):
            engine.reconcile_evidence([edited], valid_time=FEB, expected_binding=initial, snapshot_hash="new")
    assert ledger.get_binding() == initial
    assert engine.last_system_time == recorded
    assert engine.current_assertions == {old.scoped_id(): old.as_bound_assertion()}
    assert ledger.all_assertions()[0].provenance_key() == old.provenance_key()
    assert len(ledger.history("component:a:exists@fixture.py")) == 1
    assert "original" in dag.get_belief("component:a:exists@fixture.py").description
    ledger.close()
    engine, ledger, dag = init_engine(path)
    try:
        assert ledger.get_binding() == initial
        assert engine.last_system_time == recorded
        with pytest.raises(CorpusBindingError, match="verified ledger binding"):
            engine.reconcile_evidence([edited])
        engine.reconcile_evidence([edited], valid_time=FEB, expected_binding=initial, snapshot_hash="new")
        assert ledger.get_binding().snapshot_sequence == 2
        assert ledger.get_binding().last_snapshot_hash == "new"
        assert ledger.all_assertions()[0].provenance_key() == edited.provenance_key()
        assert [r["valid_from"] for r in ledger.history("component:a:exists@fixture.py")] == [JAN, FEB]
    finally:
        ledger.close()


def test_failed_bootstrap_binding_and_marker_are_atomic(tmp_path, monkeypatch):
    engine, ledger, dag = init_engine(tmp_path / "initial.db")
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    binding = pipeline._expected_binding("initial")
    item = Assertion("a", "A", "a.py", "component", "exists")
    real = ledger.mark_initialized

    def fail_after_marker(now):
        real(now)
        assert ledger.get_binding().snapshot_sequence == 1
        assert ledger.current_beliefs()
        raise RuntimeError("after marker write")

    with monkeypatch.context() as injected:
        injected.setattr(ledger, "mark_initialized", fail_after_marker)
        with pytest.raises(RuntimeError, match="after marker"):
            engine.bootstrap([item], binding=binding)
    assert ledger.get_binding() is None
    assert ledger.last_recorded_time() is None
    assert ledger.all_assertions() == []
    assert engine.current_assertions == {}
    assert dag.all_beliefs() == []
    engine.bootstrap([item], binding=binding)
    assert ledger.get_binding().snapshot_sequence == 1
    ledger.close()


def test_real_empty_live_snapshot_in_excluded_tree_and_restart(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / ".graphifyignore").write_text("!*\n", encoding="utf-8")
    for directory in ("archives", "workspace", "graphify-presentation"):
        subtree = corpus / directory / "nested"
        subtree.mkdir(parents=True)
        (subtree / "contamination.py").write_text("def outside_scope(): pass\n", encoding="utf-8")
    file = corpus / "source.py"
    file.write_text("def tracked():\n    return 1\n", encoding="utf-8")
    db = tmp_path / "empty_live.db"
    engine, ledger, dag = init_engine(db)
    pipeline = LiveGraphifyPipeline(corpus, engine=engine)
    created = pipeline.bootstrap(valid_time=JAN)
    assert {a.source_file for a in created} == {"source.py"}
    assert any("tracked" in a.subject_id for a in created)
    initial = engine.last_system_time
    file.unlink()
    reconciled = pipeline.reconcile_live(valid_time=MAR).revalidation_report
    assert reconciled.invalidated_count == len(created)
    assert ledger.get_binding().snapshot_sequence == 2
    assert ledger.all_assertions() == []
    assert ledger.as_of_valid_time(FEB, initial)
    ledger.close()
    engine, ledger, dag = init_engine(db)
    try:
        assert engine.current_assertions == {}
        assert all(b.status == "INVALIDATED" for b in dag.all_beliefs())
        assert ledger.as_of_valid_time(FEB, initial)
        source = corpus / "new.py"
        source.write_text("def replacement():\n    return 2\n", encoding="utf-8")
        updated = LiveGraphifyPipeline(corpus, engine=engine).reconcile_live()
        assert updated.revalidation_report.added_count > 0
        assert ledger.get_binding().snapshot_sequence == 3
    finally:
        ledger.close()


def test_authoritative_empty_api_updates_bound_lineage(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    app = create_app(tmp_path / "api-empty.db", corpus)
    engine = app.state.engine
    pipeline = LiveGraphifyPipeline(corpus, engine=engine)
    first = Assertion("a", "A", "a.py", "component", "exists")
    second = Assertion("b", "B", "b.py", "component", "exists")
    engine.bootstrap([first, second], JAN, binding=pipeline._expected_binding("boot"))
    with TestClient(app) as client:
        isolated = tmp_path / "other"
        isolated.mkdir()
        rejected = client.post("/api/reconcile", json={"new_assertions": [], "codebase_path": str(isolated)})
        assert rejected.status_code == 409
        assert app.state.ledger.get_binding().snapshot_sequence == 1
        single = client.post("/api/reconcile", json={"new_assertions": [], "changed_file": "a.py"})
        assert single.status_code == 200
        assert single.json()["affected_belief_ids"] == ["component:a:exists@a.py"]
        assert app.state.ledger.get_binding().last_snapshot_hash.startswith("assertions:")
        final = client.post("/api/reconcile", json={"new_assertions": []})
        assert final.status_code == 200
        assert final.json()["affected_belief_ids"] == ["component:b:exists@b.py"]
        assert client.get("/api/assertions").json() == []
        assert app.state.ledger.get_binding().snapshot_sequence == 3


def test_unmarked_omitted_source_does_not_retract_bound_evidence(tmp_path, monkeypatch):
    import json

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / ".graphifyignore").write_text("!*\n", encoding="utf-8")
    (corpus / "x.py").write_text("def relevant():\n    return 1\n", encoding="utf-8")
    engine, ledger, _ = init_engine(tmp_path / "partial.db")
    pipeline = LiveGraphifyPipeline(corpus, engine=engine)
    boot = pipeline.bootstrap()
    graph, manifest = corpus / "graphify-out/graph.json", corpus / "graphify-out/manifest.json"
    raw = json.loads(graph.read_text(encoding="utf-8"))
    raw["nodes"] = []
    raw["edges"] = []
    graph.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr("ri.live_pipeline.run_graphify_update", lambda *args, **kwargs: (graph, manifest))
    initial = ledger.get_binding()
    try:
        with pytest.raises(GraphifyExecutionError, match="omitted"):
            pipeline.reconcile_live()
        assert ledger.get_binding() == initial
        assert len(ledger.all_assertions()) == len(boot)
        assert len(ledger.current_beliefs()) == len(boot)
    finally:
        ledger.close()


def test_empty_bound_bootstrap_survives_restart_and_rejects_rebootstrap(tmp_path):
    corpus = tmp_path / "empty"
    corpus.mkdir()
    (corpus / ".graphifyignore").write_text("!*\n", encoding="utf-8")
    db = tmp_path / "initialized_empty.db"
    engine, ledger, _ = init_engine(db)
    assert LiveGraphifyPipeline(corpus, engine=engine).bootstrap() == []
    when_initialized = engine.last_system_time
    ledger.close()
    engine, ledger, dag = init_engine(db)
    try:
        assert engine.last_system_time == when_initialized
        assert engine.current_assertions == {}
        assert dag.all_beliefs() == []
        assert ledger.get_binding().snapshot_sequence == 1
        with pytest.raises(CorpusBindingError, match="already bound"):
            LiveGraphifyPipeline(corpus, engine=engine).bootstrap()
    finally:
        ledger.close()


def test_earlier_canonical_schema_is_rejected_without_rewriting_ledger(tmp_path):
    db = tmp_path / "earlier_canonical.db"
    engine, ledger, _ = init_engine(db)
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    engine.bootstrap([Assertion("a", "A", "a.py", "component", "exists")],
                     binding=pipeline._expected_binding("initial"))
    ledger._con.execute("UPDATE ledger_binding SET contract_version='ri-canonical-v1'")
    ledger._con.execute("DROP TABLE ri_engine_state")
    ledger.close()
    before = hashlib.sha256(db.read_bytes()).digest()
    with pytest.raises(IncompatibleLedgerError):
        init_engine(db)
    assert hashlib.sha256(db.read_bytes()).digest() == before


def test_bound_provenance_is_owned_by_engine_and_conflicts_fail_closed(tmp_path):
    engine, ledger, _ = init_engine(tmp_path / "provenance.db")
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    item = Assertion("a", "A", "a.py", "component", "exists", support_records=({"source_location": "L1"},))
    engine.bootstrap([item], binding=pipeline._expected_binding("initial"))
    before = ledger.get_binding()
    item.support_records[0]["source_location"] = "input changed"
    engine.current_assertions[item.scoped_id()].support_records[0]["source_location"] = "view changed"
    assert engine.current_assertions[item.scoped_id()].support_records == ({"source_location": "L1"},)
    with pytest.raises(ValueError, match="Conflicting assertion"):
        engine.reconcile_evidence([item, replace(item, label="conflict")], expected_binding=before)
    with pytest.raises(ValueError, match="normalized"):
        engine.reconcile_evidence([replace(item, source_file="../a.py")], expected_binding=before)
    assert ledger.get_binding() == before
    assert len(ledger.history("component:a:exists@a.py")) == 1
    ledger.close()

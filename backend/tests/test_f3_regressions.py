"""Closure regressions for route IDs and the selected corpus boundary."""
from dataclasses import replace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion, GraphifyAdapter
from ri.app import create_app
from ri.config import init_engine
from ri.live_pipeline import LiveGraphifyPipeline, compute_corpus_identity


def test_belief_detail_supports_slash_ids_and_encoded_v3_ids(tmp_path):
    app = create_app(db_path=tmp_path / "r.db", codebase_path=tmp_path)
    ast = {
        "nodes": [{"id": "compat", "label": "Compatibility", "source_file": "pkg/core.py",
                   "file_type": "code"}],
        "edges": [],
    }
    adapter = GraphifyAdapter(tmp_path / "raw.json")
    ordinary = adapter.load_payload(ast, {})[0]
    legacy = Assertion("legacy/segment", "Slash ID", "legacy.py", "component", "exists")
    app.state.engine.bootstrap([ordinary, legacy])
    expected = {"component:legacy/segment", "component:compat:exists@pkg%2Fcore.py"}
    with TestClient(app) as client:
        listing = client.get("/api/beliefs")
        assert listing.status_code == 200
        assert {row["belief_id"] for row in listing.json()} == expected
        assert client.get("/api/beliefs/").json() == listing.json()
        for bid in sorted(expected):
            response = client.get("/api/beliefs/" + quote(bid, safe=""))
            assert response.status_code == 200, (bid, response.text)
            assert response.json()["belief"]["belief_id"] == bid
        assert client.get("/api/beliefs/component%3Aabsent%2Fsub").status_code == 404
        assert client.get("/api/assertions").status_code == 200
        assert client.get("/api/dependencies").status_code == 200
        assert client.get("/api/status").status_code == 200
        assert client.get("/api/history/system", params={"as_of": app.state.engine.last_system_time}).status_code == 200


def test_explicit_corpus_boundary_does_not_inherit_parent_exclusion(tmp_path):
    parent = tmp_path / "env"
    root = parent / "src"
    root.mkdir(parents=True)
    (parent / ".graphifyignore").write_text("*\n", encoding="utf-8")
    (root / ".graphifyignore").write_text("skip.py\n", encoding="utf-8")
    (root / "main.py").write_text("def included():\n    return 1\n", encoding="utf-8")
    (root / "skip.py").write_text("def excluded():\n    return 2\n", encoding="utf-8")
    package = root / "p"
    package.mkdir()
    (package / ".graphifyignore").write_text("skip_nested.py\n", encoding="utf-8")
    (package / "skip_nested.py").write_text("def excluded_nested():\n    return 2\n", encoding="utf-8")
    (package / "mod.py").write_text("def included_nested():\n    return 3\n", encoding="utf-8")
    for name in ("archives", "workspace", "graphify-presentation", "graphify-out", ".venv"):
        artifacts = root / name
        artifacts.mkdir()
        (artifacts / "false.py").write_text("def contamination(): pass\n", encoding="utf-8")

    assert compute_corpus_identity(root)["code_files"] == ["main.py", "p/mod.py"]
    pipeline = LiveGraphifyPipeline(root)
    try:
        assert {a.source_file for a in pipeline.bootstrap()} == {"main.py", "p/mod.py"}
        control = pipeline.reconcile_live()
        assert control.revalidation_report.affected_belief_ids == set()
    finally:
        pipeline.ledger.close()


def definition(subject, file):
    return Assertion(subject, subject, file, "component", "exists")


def relationship(subject, target, file, target_kind="code"):
    return Assertion(subject, subject, file, "dependency", "uses", target, target, object_kind=target_kind)


@pytest.mark.parametrize("scope", ["a.py", None])
def test_retracts_both_directions_only_when_known_definition_is_withdrawn(tmp_path, scope):
    db = tmp_path / "orphan.db"
    engine, ledger, dag = init_engine(db)
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    removed = [
        definition("removed", "a.py"),
        relationship("removed", "caller", "b.py"),
        relationship("removed", "module", "b.py", "external_module_stub"),
        relationship("caller", "removed", "b.py"),
    ]
    unaffected = [
        definition("caller", "b.py"),
        relationship("caller", "module", "b.py", "external_module_stub"),
        relationship("caller", "symbol", "b.py", "external_symbol_stub"),
        relationship("caller", "removed", "c.py", "external_symbol_stub"),
        relationship("caller", "unknown", "c.py"),
    ]
    # Keep local and external claims at separate sources where their IDs differ.
    engine.bootstrap(removed + unaffected, binding=pipeline._expected_binding("initial"))
    before = ledger.get_binding()
    report = engine.reconcile_evidence(unaffected if scope is None else [], changed_file=scope,
                                       expected_binding=before)
    assert report.invalidated_count == len(removed)
    assert engine.current_assertions == {a.scoped_id(): a.as_bound_assertion() for a in unaffected}
    ids = {
        (f"component:{a.scoped_id()}" if a.kind == "component" else f"dependency:{a.scoped_id()}")
        for a in removed
    }
    assert report.affected_belief_ids == ids
    assert any("subject component 'removed'" in row["reason"] for row in report.detail) or scope is None
    assert any("target component 'removed'" in row["reason"] for row in report.detail) or scope is None
    assert ledger.get_binding().snapshot_sequence == before.snapshot_sequence + 1
    ledger.close()

    engine, ledger, dag = init_engine(db)
    try:
        for bid in ids:
            assert dag.get_belief(bid).status == "INVALIDATED"
            assert [r["status"] for r in ledger.history(bid)] == ["CURRENT", "INVALIDATED"]
        assert [r["status"] for r in ledger.history("dependency:caller:uses:symbol@b.py")] == ["CURRENT"]
        assert f"dependency:caller:uses:removed@c.py" in report.unaffected_belief_ids
    finally:
        ledger.close()


@pytest.mark.parametrize("survives_in_previous", [False, True])
def test_confirmed_alternative_definition_preserves_remote_occurrences(tmp_path, survives_in_previous):
    engine, ledger, _ = init_engine(tmp_path / "surviving.db")
    primary = definition("shared", "a.py")
    alternate = definition("shared", "c.py")
    outbound = relationship("shared", "other", "b.py")
    inbound = relationship("other", "shared", "b.py")
    items = [primary, outbound, inbound]
    if survives_in_previous:
        items.append(alternate)
    engine.bootstrap(items, binding=LiveGraphifyPipeline(tmp_path, engine=engine)._expected_binding("initial"))
    try:
        current = [] if survives_in_previous else [alternate]
        result = engine.reconcile_evidence(current, "a.py", expected_binding=ledger.get_binding())
        assert result.affected_belief_ids == {"component:shared:exists@a.py"}
        for edge in (inbound, outbound):
            assert edge.scoped_id() in engine.current_assertions
            assert [r["status"] for r in ledger.history(f"dependency:{edge.scoped_id()}")] == ["CURRENT"]
    finally:
        ledger.close()


def test_snapshot_can_resolve_remote_target_to_an_external_stub(tmp_path):
    engine, ledger, _ = init_engine(tmp_path / "external.db")
    inbound = relationship("other", "target", "b.py")
    engine.bootstrap([definition("target", "a.py"), inbound],
                     binding=LiveGraphifyPipeline(tmp_path, engine=engine)._expected_binding("initial"))
    try:
        external = replace(inbound, object_kind="external_module_stub")
        result = engine.reconcile_evidence([external], "a.py", expected_binding=ledger.get_binding())
        assert result.invalidated_count == 1
        assert engine.current_assertions[inbound.scoped_id()].object_kind == "external_module_stub"
        assert [r["status"] for r in ledger.history(f"dependency:{inbound.scoped_id()}")] == ["CURRENT", "CURRENT"]
    finally:
        ledger.close()


def test_contradictory_retraction_fails_before_touching_evidence_or_history(tmp_path):
    engine, ledger, _ = init_engine(tmp_path / "contradictory.db")
    edge = relationship("a", "b", "a.py")
    engine.bootstrap([definition("a", "a.py"), edge],
                     binding=LiveGraphifyPipeline(tmp_path, engine=engine)._expected_binding("initial"))
    try:
        original = ledger.get_binding()
        with pytest.raises(ValueError, match="references removed subject"):
            engine.reconcile_evidence([edge], "a.py", expected_binding=original)
        assert ledger.get_binding() == original
        assert {a.evidence_id for a in ledger.all_assertions()} == {"a:exists@a.py", edge.scoped_id()}
        assert len(ledger.history(f"dependency:{edge.scoped_id()}")) == 1
    finally:
        ledger.close()

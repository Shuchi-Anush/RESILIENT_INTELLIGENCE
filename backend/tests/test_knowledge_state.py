"""Focused regressions reproduced on the unmodified 004A source copy."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion, GraphifyAdapter, RepresentationContractError
from ri.app import create_app
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger
from ri.config import init_engine
from ri.live_pipeline import GraphifyExecutionError, LiveGraphifyPipeline, compute_corpus_identity

JAN = "2026-01-01T00:00:00+00:00"
FEB = "2026-02-01T00:00:00+00:00"
MAR = "2026-03-01T00:00:00+00:00"

def assertion(name, label=None, file="fixture.py"):
    return Assertion(subject_id=name, label=label or name, source_file=file,
                     kind="component", predicate="exists")

def belief(name, parents=(), support=(), start=JAN, end=None):
    return Belief(name, name, 1.0, frozenset(support), start, end,
                  parent_belief_ids=frozenset(parents))

def test_fix04_global_authoritative_empty_snapshot(tmp_path):
    app = create_app(db_path=tmp_path / "scope.db")
    app.state.engine.bootstrap([assertion("a"), assertion("b", file="other.py")], valid_time=JAN)
    with TestClient(app) as client:
        response = client.post("/api/reconcile", json={"new_assertions": [], "valid_time": MAR})
        assert response.status_code == 200
        assert response.json()["invalidated_count"] == 2
        assert client.get("/api/assertions").json() == []

def test_fix05_retry_after_failed_begin_does_not_autocommit(tmp_path):
    path = tmp_path / "locked.db"
    ledger = BitemporalLedger(path)
    ledger._con.execute("PRAGMA busy_timeout=0")
    blocker = sqlite3.connect(path, isolation_level=None)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"), ledger.transaction():
            pytest.fail("BEGIN should have failed while another connection holds the lock")
        blocker.execute("ROLLBACK")
        with pytest.raises(RuntimeError, match="abort"), ledger.transaction():
            ledger.save_assertions([assertion("retry")])
            raise RuntimeError("abort")
        assert ledger.all_assertions() == []
    finally:
        blocker.close()
        ledger.close()

def test_fix06_retraction_preserves_earlier_as_of_answer(tmp_path):
    engine, ledger, _ = init_engine(tmp_path / "time.db")
    try:
        engine.bootstrap([assertion("a")], valid_time=JAN)
        initial = engine.last_system_time
        before = ledger.as_of_valid_time(FEB, system_time=initial)
        assert [r["belief_id"] for r in before] == ["component:a"]
        engine.reconcile_evidence([], valid_time=MAR)
        after = ledger.as_of_valid_time(FEB, system_time=initial)
        assert [r["belief_id"] for r in after] == ["component:a"]
        assert after[0]["valid_to"] is None
        assert after[0]["status"] == "CURRENT"
    finally:
        ledger.close()

def test_fix07_normal_restart_after_complete_retraction(tmp_path):
    path = tmp_path / "empty.db"
    engine, ledger, _ = init_engine(path)
    engine.bootstrap([assertion("a")], valid_time=JAN)
    engine.reconcile_evidence([], valid_time=MAR)
    ledger.close()
    reopened, ledger, dag = init_engine(path)
    try:
        assert reopened.current_assertions == {}
        assert dag.get_belief("component:a").status == "INVALIDATED"
        assert len(ledger.history("component:a")) == 2
        with pytest.raises(RuntimeError, match="bootstrapped"):
            reopened.bootstrap([])
        reopened.reconcile_evidence([assertion("new")])
        assert set(reopened.current_assertions) == {"new:exists"}
    finally:
        ledger.close()

def test_fix08_edit_one_support_does_not_erase_other_support(tmp_path):
    engine, ledger, dag = init_engine(tmp_path / "supports.db")
    try:
        first, second = assertion("a"), assertion("b")
        engine.bootstrap([first, second], valid_time=JAN)
        composite = belief("composite", support=[first.evidence_id, second.evidence_id])
        ledger.upsert(composite)
        dag.add_belief(composite)
        engine.reconcile_evidence([assertion("a", "edited"), second], valid_time=MAR)
        current = dag.get_belief("composite")
        assert current.evidence_ids == composite.evidence_ids
        assert current.description == composite.description
        assert current.status == "STALE"
        assert "composite" in {b.belief_id for b in dag.beliefs_depending_on(second.evidence_id)}
    finally:
        ledger.close()

def test_fix09_cycle_rejected_without_touching_existing_index():
    dag = BeliefDAG()
    dag.add_belief(belief("a", parents=["b"]))
    with pytest.raises(ValueError, match="[Cc]ycle"):
        dag.add_belief(belief("b", parents=["a"]))
    assert [item.belief_id for item in dag.all_beliefs()] == ["a"]
    assert [item.belief_id for item in dag.derived_beliefs_for("b")] == ["a"]


def test_fix04_file_scope_preserves_other_sources_and_global_applies_changes(tmp_path):
    engine, ledger, dag = init_engine(tmp_path / "files.db")
    with ledger.transaction():
        with pytest.raises(RuntimeError, match="ownership"):
            engine.bootstrap([])
    first, second = assertion("a"), assertion("b", file="elsewhere.py")
    engine.bootstrap([first, second])
    report = engine.reconcile_evidence([first, second], changed_file="fixture.py")
    assert report.affected_belief_ids == set()
    first_system_time = engine.last_system_time
    with pytest.raises(ValueError, match="conflicts"):
        engine.reconcile_evidence([replace(second, source_file="fixture.py")], "fixture.py")
    with pytest.raises(ValueError, match="authoritative"):
        engine.reconcile_evidence(None)
    assert engine.last_system_time == first_system_time
    engine.reconcile_evidence([], "fixture.py")
    assert engine.current_assertions == {second.evidence_id: second}
    assert dag.get_belief("component:b").status == "CURRENT"
    third = assertion("c", file="third.py")
    global_report = engine.reconcile_evidence([third])
    assert global_report.affected_belief_ids == {"component:b", "component:c"}
    assert ledger.all_assertions() == [third]
    ledger.close()


@pytest.mark.parametrize("producer_result", ["absent", "malformed", "unstamped", "omitted", "stale", "failed"])
def test_fix04_failed_or_incomplete_live_snapshot_cannot_retract(tmp_path, monkeypatch, producer_result):
    engine, ledger, dag = init_engine(tmp_path / "live.db")
    first = assertion("a")
    graph, manifest = tmp_path / "graph.json", tmp_path / "manifest.json"
    (tmp_path / "fixture.py").write_text("def a(): pass", encoding="utf-8")
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine, ledger=ledger, dag=dag)
    identity = compute_corpus_identity(tmp_path)
    engine.bootstrap([first], binding=pipeline._expected_binding(identity["snapshot_hash"]))
    before = engine.last_system_time
    if producer_result != "absent":
        graph.write_text('{"nodes": [], "edges": []}', encoding="utf-8")
        manifest.write_text('{"fixture.py": {"ast_hash": ""}}', encoding="utf-8")
    if producer_result == "malformed":
        graph.write_text('{"nodes": []}', encoding="utf-8")
    if producer_result == "stale":
        manifest.write_text('{"fixture.py": {"ast_hash": "wrong"}}', encoding="utf-8")
    if producer_result == "omitted":
        manifest.write_text("{}", encoding="utf-8")

    def producer(path, **kwargs):
        if producer_result == "failed":
            raise GraphifyExecutionError("failed extraction")
        return graph, manifest

    monkeypatch.setattr("ri.live_pipeline.run_graphify_update", producer)
    with pytest.raises(GraphifyExecutionError):
        pipeline.reconcile_live()
    assert engine.current_assertions == {first.scoped_id(): first.as_bound_assertion()}
    assert engine.last_system_time == before
    assert len(ledger.history("component:a:exists@fixture.py")) == 1
    ledger.close()


@pytest.mark.parametrize("operation", ["save_assertions", "upsert", "stage_updates"])
def test_fix05_failed_update_retains_old_state_on_restart(tmp_path, monkeypatch, operation):
    path = tmp_path / "rollback.db"
    engine, ledger, dag = init_engine(path)
    first, second = assertion("a"), assertion("b")
    engine.bootstrap([first, second], valid_time=JAN)
    initial = engine.last_system_time
    target = dag if operation == "stage_updates" else ledger
    real = getattr(target, operation)

    def fail_after_write(*args, **kwargs):
        real(*args, **kwargs)
        assert ledger._con.in_transaction
        raise RuntimeError("injected failure")

    with monkeypatch.context() as failing:
        failing.setattr(target, operation, fail_after_write)
        with pytest.raises(RuntimeError, match="injected failure"):
            engine.reconcile_evidence([assertion("a", "edited")], valid_time=FEB)
    assert engine.last_system_time == initial
    assert engine.current_assertions == {a.evidence_id: a for a in (first, second)}
    assert dag.get_belief("component:b").status == "CURRENT"
    assert ledger.all_assertions() == [first, second]
    assert len(ledger.history("component:a")) == 1
    ledger.close()
    restarted, ledger, dag = init_engine(path)
    assert restarted.last_system_time == initial
    assert dag.get_belief("component:b").status == "CURRENT"
    restarted.reconcile_evidence([assertion("a", "edited")], valid_time=FEB)
    assert ledger.all_assertions() == [assertion("a", "edited")]
    assert dag.get_belief("component:b").status == "INVALIDATED"
    assert len(ledger.history("component:a")) == 2
    ledger.close()


def test_fix05_caller_transactions_are_not_owned_by_engine(tmp_path):
    engine, ledger, _ = init_engine(tmp_path / "caller.db")
    engine.bootstrap([])
    ledger._con.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(RuntimeError, match="Caller-owned"):
            ledger.save_assertions([assertion("a")])
        assert ledger._con.in_transaction
    finally:
        ledger._con.execute("ROLLBACK")
    with ledger.transaction():
        ledger.save_assertions([assertion("a")])
        with pytest.raises(RuntimeError, match="ownership"):
            engine.reconcile_evidence([])
    assert ledger.all_assertions() == [assertion("a")]
    ledger.close()


def test_fix05_second_writer_does_not_share_transaction_or_rollback(tmp_path):
    ledger = BitemporalLedger(tmp_path / "thread-ownership.db")
    pending, independent = assertion("rollback"), assertion("commit")
    ready = Event()

    def write_independently():
        ready.set()
        ledger.save_assertions([independent])

    with ThreadPoolExecutor(max_workers=1) as worker:
        with pytest.raises(RuntimeError, match="first writer abort"), ledger.transaction():
            ledger.save_assertions([pending])
            second = worker.submit(write_independently)
            assert ready.wait(timeout=5)
            with pytest.raises(TimeoutError):
                second.result(timeout=0.15)
            raise RuntimeError("first writer abort")
        second.result(timeout=5)
    assert ledger.all_assertions() == [independent]
    ledger.close()


def test_fix06_retrospective_correction_and_utc_boundaries_persist(tmp_path):
    path = tmp_path / "bitemporal.db"
    engine, ledger, _ = init_engine(path)
    engine.bootstrap([assertion("a", "original")], valid_time=FEB, valid_to=MAR)
    original = engine.last_system_time
    engine.reconcile_evidence([assertion("a", "corrected")], valid_time=JAN, valid_to=FEB)
    corrected = engine.last_system_time
    assert corrected > original
    with pytest.raises(ValueError, match="valid_to"):
        engine.reconcile_evidence([assertion("a", "invalid")], valid_time=MAR, valid_to=MAR)
    assert engine.last_system_time == corrected
    ledger.close()

    engine, ledger, _ = init_engine(path)
    try:
        older, newer = ledger.history("component:a")
        assert (older["valid_from"], older["valid_to"], older["system_to"]) == (FEB, MAR, corrected)
        assert (newer["valid_from"], newer["valid_to"], newer["system_to"]) == (JAN, FEB, None)
        assert ledger.as_of_valid_time(FEB, original)[0]["description"].startswith("Component 'original'")
        assert ledger.as_of_valid_time(JAN, original) == []
        assert ledger.as_of_valid_time(MAR, original) == []
        assert ledger.as_of_valid_time(JAN, corrected)[0]["description"].startswith("Component 'corrected'")
        assert ledger.as_of_valid_time("2026-02-01T05:30:00+05:30", corrected) == []
        assert ledger.as_of_system_time(corrected)[0]["system_from"] == corrected
        assert engine.last_system_time == corrected
    finally:
        ledger.close()


def test_fix07_initialized_empty_marker_and_unknown_validity(tmp_path):
    path = tmp_path / "never-populated.db"
    engine, ledger, _ = init_engine(path)
    assert engine.last_system_time is None
    engine.bootstrap([])
    initialized = engine.last_system_time
    assert initialized is not None
    ledger.close()
    engine, ledger, dag = init_engine(path)
    assert engine.last_system_time == initialized
    assert engine.current_assertions == {}
    assert dag.all_beliefs() == []
    with pytest.raises(RuntimeError, match="bootstrapped"):
        engine.bootstrap([])
    engine.reconcile_evidence([assertion("a")])
    current = ledger.history("component:a")[0]
    assert (current["valid_from"], current["valid_to"]) == ("", None)
    assert ledger.as_of_valid_time(MAR) == []
    ledger.close()


def test_fix08_partial_and_total_retraction_persists_support_and_propagates(tmp_path):
    path = tmp_path / "composite.db"
    engine, ledger, dag = init_engine(path)
    first, second = assertion("a"), assertion("b")
    engine.bootstrap([first, second], valid_time=JAN)
    support = [first.evidence_id, second.evidence_id]
    for item in [belief("composite", support=support), belief("child", parents=["composite"])]:
        ledger.upsert(item)
        dag.add_belief(item)
    assert len(dag.beliefs_depending_on(first.evidence_id)) == 2
    report = engine.reconcile_evidence([second], valid_time=FEB)
    assert report.affected_belief_ids == {"component:a", "composite", "child"}
    assert [entry["belief_id"] for entry in report.detail].index("composite") < [
        entry["belief_id"] for entry in report.detail].index("child")
    assert dag.get_belief("child").status == "STALE"
    ledger.close()
    engine, ledger, dag = init_engine(path)
    assert dag.get_belief("composite").evidence_ids == frozenset(support)
    assert dag.get_belief("composite").status == "STALE"
    engine.reconcile_evidence([], valid_time=MAR)
    assert dag.get_belief("composite").status == "INVALIDATED"
    assert dag.get_belief("child").status == "INVALIDATED"
    ledger.close()
    engine, ledger, dag = init_engine(path)
    assert dag.get_belief("composite").evidence_ids == frozenset(support)
    assert dag.get_belief("child").parent_belief_ids == {"composite"}
    engine.reconcile_evidence([first], valid_time=JAN)
    assert dag.get_belief("composite").status == "STALE"
    assert dag.get_belief("child").status == "STALE"
    assert dag.get_belief("component:a").status == "CURRENT"
    assert len(dag.beliefs_depending_on(first.evidence_id)) == 2
    ledger.close()


def test_fix09_diamond_batch_and_reference_encapsulation():
    dag = BeliefDAG()
    entries = [belief("root"), belief("left", ["root", "root"]), belief("right", ["root"]),
               belief("tip", ["left", "right"])]
    dag.add_beliefs(entries[::-1])
    assert [item.belief_id for item in dag.transitive_dependent_beliefs({"root"})] == ["left", "right", "tip"]
    with pytest.raises(ValueError, match="cycle"):
        dag.add_belief(belief("self", ["self"]))
    with pytest.raises(ValueError, match="cycle"):
        dag.add_beliefs([belief("unrelated"), belief("root", ["tip"])])
    entries[0].parent_belief_ids = frozenset({"tip"})
    dag.get_belief("root").parent_belief_ids = frozenset({"tip"})
    assert dag.get_belief("root").parent_belief_ids == frozenset()
    assert dag.get_belief("unrelated") is None


def test_fix08_partial_parent_loss_leaves_composite_for_review(tmp_path):
    engine, ledger, dag = init_engine(tmp_path / "mixed-support.db")
    first, second = assertion("a"), assertion("b")
    engine.bootstrap([first, second])
    parent_ids = {"component:a", "component:b"}
    composite = belief("composite", parents=parent_ids)
    ledger.upsert(composite)
    dag.add_belief(composite)
    engine.reconcile_evidence([second])
    current = dag.get_belief("composite")
    assert current.status == "STALE"
    assert current.parent_belief_ids == parent_ids
    assert dag.get_belief("component:a").status == "INVALIDATED"
    assert dag.get_belief("component:b").status == "CURRENT"
    engine.reconcile_evidence([])
    assert dag.get_belief("composite").status == "INVALIDATED"
    assert len(ledger.history("composite")) == 3
    ledger.close()


def test_fix09_persisted_cycle_is_rejected_and_retained_as_evidence(tmp_path):
    path = tmp_path / "cycle.db"
    ledger = BitemporalLedger(path)
    with ledger.transaction():
        ledger.upsert(belief("a"), JAN)
        ledger.upsert(belief("b", ["a"]), FEB)
        ledger.upsert(belief("c", ["b"]), MAR)
        ledger.save_assertions([assertion("a")])
    with pytest.raises(ValueError, match="cycle"), ledger.transaction():
        ledger.save_assertions([assertion("unrelated")])
        ledger.upsert(belief("a", ["c"]))
    assert ledger.all_assertions() == [assertion("a")]
    assert len(ledger.history("a")) == 1
    # Model a pre-existing legacy cycle created outside the ledger API.
    ledger._con.execute("""UPDATE beliefs SET parent_belief_ids = '["c"]' WHERE belief_id = 'a'""")
    ledger.close()
    with pytest.raises(ValueError, match="cycle"):
        init_engine(path)
    reopened = BitemporalLedger(path)
    assert {r["belief_id"]: r["parent_belief_ids"] for r in reopened.current_beliefs()}["a"] == '["c"]'
    reopened.close()


def test_004a_clustered_artifact_cannot_enter_the_current_contract():
    previous = Path(__file__).resolve().parents[1] / "fixtures" / "ri-verification" / "live"
    unchanged = previous / "unchanged-raw-to-clustered"
    source_hashes = json.loads((unchanged / "sources.json").read_text(encoding="utf-8"))
    assert source_hashes["before"] == source_hashes["after_edit"]
    raw = GraphifyAdapter(previous / "bootstrap/graph/graph.json").load()
    assert raw
    with pytest.raises(RepresentationContractError, match="requires raw"):
        GraphifyAdapter(unchanged / "graph/graph.json").load()

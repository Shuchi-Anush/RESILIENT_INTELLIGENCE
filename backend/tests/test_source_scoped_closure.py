"""Contract-aligned complement to independent acceptance case B02."""
import hashlib

import pytest

from ri.adapter import GraphifyAdapter
from ri.belief_dag import Belief
from ri.canonical_contract import RepresentationContractError, normalize_graph_payload
from ri.config import init_engine
from ri.live_pipeline import LiveGraphifyPipeline
from ri.revalidate import IncompatibleLedgerError


def raw_graph(definition: str, occurrences: list[str]) -> dict:
    nodes = [
        {"id": "common", "label": "Same label", "source_file": definition, "file_type": "code"},
        {"id": "unrelated", "label": "Same label", "source_file": definition, "file_type": "code"},
        {"id": "target", "label": "Target", "source_file": "target.py", "file_type": "code"},
    ]
    edges = [
        {"source": "common", "target": "target", "relation": "calls", "source_file": path,
         "source_location": location, "_origin": "ast", "confidence": "EXTRACTED"}
        for path in occurrences for location in ("L1", "L7")
    ]
    edges.extend(
        {"source": "common", "target": "target", "relation": "uses",
         "source_file": path, "source_location": "L4"} for path in occurrences
    )
    edges.append({"source": "unrelated", "target": "target", "relation": "calls",
                  "source_file": definition, "source_location": "L2"})
    return {"nodes": nodes, "edges": edges, "multigraph": True}


@pytest.mark.parametrize(("retained", "added"), [("a.py", "b.py"), ("b.py", "a.py")])
def test_b02_clarified_independent_source_occurrences_survive_restart(tmp_path, retained, added):
    # The defining file deliberately switches between snapshots. The surviving
    # relationship occurrence still belongs to the file that supports it.
    first = raw_graph(retained, [retained])
    both = raw_graph(added, [added, retained])
    reversed_both = {**both, "nodes": list(reversed(both["nodes"])), "edges": list(reversed(both["edges"]))}
    adapter = GraphifyAdapter(tmp_path / "synthetic-raw.json")
    initial = adapter.load_payload(first, {})
    combined = adapter.load_payload(both, {})
    assert all(a.semantic_key() == b.semantic_key() and a.provenance_key() == b.provenance_key()
               for a, b in zip(combined, adapter.load_payload(reversed_both, {}), strict=True))
    assert adapter.load_payload(both, {}) == combined

    expected = {f"common:{relation}:target@{path}"
                for relation in ("calls", "uses") for path in (retained, added)}
    actual = {a.evidence_id: a for a in combined if a.subject_id == "common" and a.object_id}
    assert set(actual) == expected
    keep_id = f"common:calls:target@{retained}"
    other_id = f"common:calls:target@{added}"
    for path, key in ((retained, keep_id), (added, other_id)):
        assert actual[key].source_file == path
        assert actual[key].source_locations == ("L1", "L7")
        assert {(r["source_file"], r["source_location"]) for r in actual[key].support_records} == {
            (path, "L1"), (path, "L7"),
        }
    assert f"unrelated:calls:target@{added}" in {a.evidence_id for a in combined}

    db = tmp_path / "scoped.db"
    engine, ledger, dag = init_engine(db)
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    engine.bootstrap(initial, binding=pipeline._expected_binding("initial"))
    direct_id = f"dependency:{keep_id}"
    downstream = Belief("derived:retained", "Depends on the surviving occurrence", 1.0,
                        evidence_ids=frozenset({keep_id}))
    ledger.upsert(downstream)
    dag.add_belief(downstream)
    report = engine.reconcile_evidence(combined, expected_binding=ledger.get_binding(), snapshot_hash="both")
    assert direct_id not in report.affected_belief_ids
    assert downstream.belief_id not in report.affected_belief_ids
    assert ledger.get_binding().snapshot_sequence == 2
    ledger.close()

    engine, ledger, dag = init_engine(db)
    try:
        assert engine.current_assertions[keep_id].provenance_key() == actual[keep_id].provenance_key()
        assert engine.current_assertions[other_id].provenance_key() == actual[other_id].provenance_key()
        assert dag.get_belief(downstream.belief_id).evidence_ids == {keep_id}
        no_change = engine.reconcile_evidence(adapter.load_payload(reversed_both, {}),
                                               expected_binding=ledger.get_binding(), snapshot_hash="both")
        assert not no_change.affected_belief_ids and no_change.provenance_updated_count == 0
        report = engine.reconcile_evidence(initial, expected_binding=ledger.get_binding(), snapshot_hash="again")
        assert report.affected_belief_ids >= {f"dependency:{other_id}"}
        assert direct_id not in report.affected_belief_ids
        assert downstream.belief_id not in report.affected_belief_ids
        assert set(a.source_file for a in ledger.all_assertions() if a.subject_id == "common") == {retained}
        assert len(ledger.history(direct_id)) == 1
        assert dag.get_belief(downstream.belief_id).status == "CURRENT"
        assert dag.get_belief(f"dependency:{other_id}").status == "INVALIDATED"
    finally:
        ledger.close()


def test_ambiguous_raw_node_ids_are_rejected_independent_of_order():
    snapshot = raw_graph("a.py", ["a.py", "b.py"])
    snapshot["nodes"].append({"id": "common", "label": "Same label",
                              "source_file": "b.py", "file_type": "code"})
    for nodes in (snapshot["nodes"], list(reversed(snapshot["nodes"]))):
        with pytest.raises(RepresentationContractError, match="Ambiguous duplicate raw node ID"):
            normalize_graph_payload({**snapshot, "nodes": nodes})


def test_domain_validity_unknown_after_retraction_and_restart(tmp_path):
    db = tmp_path / "unknown.db"
    engine, ledger, _ = init_engine(db)
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    adapter = GraphifyAdapter(tmp_path / "synthetic.json")
    assertions = adapter.load_payload(raw_graph("a.py", ["a.py"]), {})
    engine.bootstrap(assertions, binding=pipeline._expected_binding("initial"))
    before = engine.last_system_time
    assert {r["valid_from"] for r in ledger.as_of_system_time(before)} == {""}
    engine.reconcile_evidence([], expected_binding=ledger.get_binding(), snapshot_hash="empty")
    after = engine.last_system_time
    ledger.close()
    engine, ledger, _ = init_engine(db)
    try:
        assert engine.current_assertions == {}
        assert after > before
        assert not ledger.as_of_valid_time("2026-06-01T00:00:00+00:00", system_time=after)
        for row in ledger.as_of_system_time(after):
            assert (row["valid_from"], row["valid_to"], row["status"]) == ("", None, "INVALIDATED")
    finally:
        ledger.close()


def test_v2_contract_rejected_on_reopen_without_migration(tmp_path):
    db = tmp_path / "prior_version.db"
    engine, ledger, _ = init_engine(db)
    pipeline = LiveGraphifyPipeline(tmp_path, engine=engine)
    engine.bootstrap([], binding=pipeline._expected_binding("initial"))
    ledger._con.execute("UPDATE ledger_binding SET contract_version='ri-canonical-v2'")
    ledger.close()
    before = hashlib.sha256(db.read_bytes()).digest()
    with pytest.raises(IncompatibleLedgerError, match="Canonical contract mismatch"):
        init_engine(db)
    assert hashlib.sha256(db.read_bytes()).digest() == before

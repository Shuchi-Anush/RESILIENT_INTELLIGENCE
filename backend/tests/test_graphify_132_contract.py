"""Focused RI contract tests using synthetic records and no upstream execution."""
import json
from unittest.mock import patch

import pytest

from ri.belief_dag import LedgerBinding
from ri.canonical_contract import RepresentationContractError, normalize_graph_payload
from ri.graphify_product import GraphifyProductError, GraphSnapshot, _directed_presentation_edges
from ri.live_pipeline import GraphifyExecutionError, _load_complete_snapshot


def fixture():
    return {
        "nodes": [
            {"id": "a", "label": "caller", "file_type": "code", "source_file": "a.py", "source_location": "L1"},
            {"id": "b", "label": "callee", "file_type": "code", "source_file": "b.py", "source_location": "L1"},
        ],
        "edges": [{"source": "a", "target": "b", "relation": "calls", "source_file": "a.py",
                   "source_location": "L3", "confidence": "EXTRACTED", "also_seen": [
                       {"source_location": "L4", "confidence": "EXTRACTED"},
                       {"source_file": "a.py", "source_location": "L5"},
                       {"source_file": "b.py", "source_location": "L6"},
                   ]}],
    }


def assertions(payload):
    return {a.evidence_id: a.to_dict() for a in normalize_graph_payload(payload).assertions.values()
            if a.predicate == "calls"}


def test_folded_call_sites_keep_source_scope_and_order_independent_identity():
    payload = fixture()
    expected = assertions(payload)
    by_file = {a["source_file"]: a for a in expected.values()}
    assert set(by_file) == {"a.py", "b.py"}
    primary = by_file["a.py"]["support_records"]
    assert {s["source_location"] for s in primary} == {"L3", "L4", "L5"}
    assert next(s for s in primary if s["source_location"] == "L5")["confidence_tier"] == "UNSPECIFIED"
    assert {s["source_location"] for s in by_file["b.py"]["support_records"]} == {"L6"}
    payload["edges"][0]["also_seen"].reverse()
    payload["nodes"].reverse()
    assert assertions(payload) == expected


def test_nested_attribution_must_be_part_of_the_selected_corpus(tmp_path):
    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("pass\n", encoding="utf-8")
    payload = fixture()
    payload["edges"][0]["also_seen"][0]["source_file"] = "b.py"
    graph = tmp_path / "graph.json"
    manifest = tmp_path / "manifest.json"
    graph.write_text(json.dumps(payload), encoding="utf-8")
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(GraphifyExecutionError, match="attribution outside"):
        _load_complete_snapshot(tmp_path, graph, manifest, {"code_files": ["a.py"]})


def test_reverse_stamp_only_affects_undirected_presentation():
    marked = {"source": "b", "target": "a", "_src": "a", "_tgt": "b", "relation": "calls",
              "source_file": "a.py", "reverse_call": {"source_file": "b.py", "source_location": "L5"}}
    projected = _directed_presentation_edges({"directed": False, "links": [marked]})
    assert [(r["source"], r["target"]) for r in projected] == [("a", "b"), ("b", "a")]
    assert projected[1]["source_file"] == "b.py" and projected[1]["confidence"] == "UNSPECIFIED"
    assert projected[1]["_ri_reverse_call"] and projected[1]["confidence_score"] == 0.0
    assert "_ri_reverse_call" not in projected[0]
    supplied = dict(marked, _ri_reverse_call=True)
    assert "_ri_reverse_call" not in _directed_presentation_edges({"directed": True, "links": [supplied]})[0]
    assert len(_directed_presentation_edges({"directed": True, "links": [marked]})) == 1
    explicit = {"source": "b", "target": "a", "relation": "calls"}
    assert len(_directed_presentation_edges({"directed": False, "links": [marked, explicit]})) == 2
    clustered = {"nodes": [{"id": "a", "community": 0}], "links": [marked], "directed": False}
    with pytest.raises(RepresentationContractError):
        normalize_graph_payload(clustered)


def test_old_binding_rejected_before_a_source_or_ledger_is_opened():
    binding = LedgerBinding("synthetic", "unused", "graphify", "0.9.129", "ri-canonical-v3", {}, "a", "b")
    with patch("ri.graphify_product.resolve_graphify_runtime", return_value={"provider": "graphify", "version": "0.9.133"}):
        with patch("ri.graphify_product.local_workspace_path", side_effect=AssertionError("old corpus was opened")):
            for clustered in (False, True):
                with pytest.raises(GraphifyProductError) as failure:
                    GraphSnapshot.load(binding, clustered=clustered)
                assert (failure.value.status, failure.value.code) == (409, "extractor_mismatch")

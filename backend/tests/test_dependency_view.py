"""Validate the interactive projection against an independently specified DAG."""
from types import SimpleNamespace

from ri.adapter import Assertion
from ri.belief_dag import Belief
from ri.dependency_view import DependencySnapshot


def _belief(name, parent_ids=(), evidence_ids=()):
    return Belief(
        name, f"belief {name}", 1.0,
        parent_belief_ids=frozenset(parent_ids), evidence_ids=frozenset(evidence_ids),
        valid_from="2026-01-01T00:00:00Z",
    )


def _snapshot(beliefs, evidence=()):
    assertions = {item: Assertion(item, "display " + item, "src.py", "component", "exists", evidence_id=item,
                                 source_locations=("L7",)) for item in evidence}
    derived = SimpleNamespace(is_pending=True, last_error=None, has_derived_belief=lambda key: key == "join")
    return DependencySnapshot("rev", None, assertions, beliefs, derived)


def test_directed_lineage_diamond_and_historical_unavailable_refs():
    result = _snapshot([
        _belief("root", evidence_ids=("input",)),
        _belief("left", ("root",)),
        _belief("right", ("root",)),
        _belief("join", ("left", "right"), ("historical",)),
        _belief("outside"),
    ], ("input",))
    assert result.summary.node_count == 6
    assert result.summary.edge_count == 5
    assert result.summary.unavailable_dependency_count == 1
    parents = result.lineage("join", "parents", 4, 48, 96)
    assert not parents.truncated
    assert {node.id for node in parents.nodes} == {
        "belief:join", "belief:left", "belief:right", "belief:root", "evidence:input",
    }
    assert {(edge.source, edge.target, edge.type) for edge in parents.edges} == {
        ("belief:left", "belief:join", "derives"), ("belief:right", "belief:join", "derives"),
        ("belief:root", "belief:left", "derives"), ("belief:root", "belief:right", "derives"),
        ("evidence:input", "belief:root", "supports"),
    }
    assert parents.nodes[0].pending_revalidation
    assert result.nodes["evidence:input"].source_location == "L7"
    assert result.nodes["belief:root"].valid_from == "2026-01-01T00:00:00Z"
    descendants = result.lineage("evidence:input", "dependents", 4, 48, 96)
    assert {edge.id for edge in descendants.edges} == {edge.id for edge in parents.edges}
    both = result.lineage("left", "both", 1, 48, 96)
    assert both.limits_reached == ["depth"]
    assert {node.full_id for node in both.nodes} == {"root", "left", "join"}
    assert not result.lineage("outside", "both", 1, 1, 1).truncated
    assert result.inventory("src.py", "evidence", None, 0, 24).total == 1
    assert result.inventory("", "belief", "PENDING", 0, 24).total == 1


def test_large_fanout_pages_without_losing_dependencies():
    count = 14000
    result = _snapshot([_belief("seed")] + [_belief(f"child-{i:05}", ("seed",)) for i in range(count)])
    assert result.summary.node_count == 14001 and result.summary.edge_count == 14000
    limited = result.lineage("seed", "dependents", 1, 120, 250)
    assert len(limited.nodes) == 120 and len(limited.edges) == 119
    assert limited.limits_reached == ["nodes"]
    edge_limited = result.lineage("seed", "dependents", 2, 120, 7)
    assert len(edge_limited.edges) == 7 and edge_limited.limits_reached == ["edges"]
    observed = set()
    for offset in range(0, count, 100):
        page = result.adjacent("seed", "dependents", offset, 100)
        assert page.total == count
        assert len(page.edges) == len(page.nodes) == 100
        assert page.next_offset == (offset + 100 if offset + 100 < count else None)
        assert all(edge.source == "belief:seed" and edge.target == node.id
                   for edge, node in zip(page.edges, page.nodes))
        observed.update(edge.id for edge in page.edges)
    assert len(observed) == count
    assert {edge.id for edge in limited.edges} <= observed
    found = result.inventory("child-", "belief", "CURRENT", 13995, 20)
    assert found.total == count and len(found.nodes) == 5 and found.next_offset is None


def test_evidence_nodes_surface_readable_assertions_and_provenance():
    dep = Assertion(
        subject_id="ri_adapter",
        label="adapter.py",
        source_file="ri/adapter.py",
        kind="dependency",
        predicate="imports",
        object_id="json",
        object_label="json",
        evidence_id="ri_adapter:imports:json@ri%2Fadapter.py",
        subject_kind="code",
        object_kind="external_module_stub",
        source_locations=("L19", "L45"),
        confidence_tier="EXTRACTED",
        upstream_origin="ast",
        support_records=(
            {"source_file": "ri/adapter.py", "source_location": "L19", "confidence_tier": "EXTRACTED", "upstream_origin": "ast"},
            {"source_file": "ri/adapter.py", "source_location": "L45", "confidence_tier": "EXTRACTED", "upstream_origin": "ast"},
        ),
        confidence_calibrated=False,
    )
    belief = Belief(
        "derived:coupled:ri_adapter",
        "Subject 'ri_adapter' maintains active multi-evidence dependency coupling",
        1.0,
        evidence_ids=frozenset({dep.evidence_id}),
        valid_from="2026-01-01T00:00:00Z",
    )
    derived = SimpleNamespace(
        is_pending=False,
        last_error=None,
        has_derived_belief=lambda k: k == belief.belief_id,
        derived_beliefs={
            belief.belief_id: SimpleNamespace(
                rule_id="R1_MULTI_EVIDENCE_COUPLING",
                research_state="SUPPORTED_VALID",
                active_supports=frozenset({dep.evidence_id}),
                evidence_ids=frozenset(),
            )
        },
    )
    snap = DependencySnapshot("rev", None, {dep.evidence_id: dep}, [belief], derived)
    ev = snap.nodes["evidence:" + dep.evidence_id]
    assert ev.label == "adapter.py imports json"
    assert ev.subject_label == "adapter.py"
    assert ev.object_label == "json"
    assert ev.object_kind == "external_module_stub"
    assert ev.source_locations == ["L19", "L45"]
    assert ev.support_record_count == 2
    assert ev.distinct_source_count == 1
    assert ev.confidence_calibrated is False
    bnode = snap.nodes["belief:" + belief.belief_id]
    assert bnode.rule_id == "R1_MULTI_EVIDENCE_COUPLING"
    assert bnode.active_support_count == 1
    assert bnode.declared_support_count == 0
    assert bnode.distinct_source_count == 1
    assert snap.inventory("imports json", "evidence", None, 0, 10).total == 1

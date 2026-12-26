"""tests/test_graphify_ri_integration.py

Deterministic integration tests for the RI codebase-intelligence subsystem.

These tests use the pre-existing Graphify fixture graph.json produced
during controlled reconnaissance (graphify-runtime-recon/output/graphify-out/).
They do NOT invoke graphify extract, do NOT require a live Graphify
environment, do NOT touch the network, and do NOT modify the fixture files.

Test coverage
-------------
1. GraphifyAdapter:
   - T1: load() returns non-empty, well-formed assertion list
   - T2: Component assertions have kind="component" and predicate="exists"
   - T3: Known structural dependency edges are present
   - T4: Idempotent loading with stable deterministic ordering
   - T5: file_hash returns valid AST hash from manifest.json
   - T6: structural_changed_nodes returns node IDs scoped to changed file

2. BeliefDAG & Dependency Indexing:
   - T7: Bootstrap marks all beliefs as CURRENT
   - T8: Direct evidence-to-belief mapping via beliefs_depending_on
   - T9: Dependency index cleanup when a belief's evidence set changes
   - T10: Transitive propagation across derived belief-to-belief dependencies

3. State Reconciliation & Evidence Changes:
   - T11: Genuine evidence change (changed, removed, added) matches exact independently
          defined affected and unaffected belief sets
   - T12: Identical evidence revalidation avoids all beliefs (no naive file-based recomputation)
   - T13: Removed evidence leaves no stale CURRENT belief (status INVALIDATED)
   - T14: Newly added assertion is represented in updated DAG and ledger state

4. Bitemporal Ledger Correctness:
   - T15: Upsert closes prior system-time record and maintains strict system-time ordering
   - T16: as_of_system_time query accurately reconstructs state at prior system time
   - T17: Valid-time interval closure and evidence retraction behavior
   - T18: Partial unique index prevents duplicate or overlapping current records
   - T19: BitemporalLedger spelling and BitemoralLedger backward-compatibility alias
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ri.adapter import Assertion, GraphifyAdapter, RepresentationContractError
from ri.belief_dag import Belief, BeliefDAG, BitemoralLedger, BitemporalLedger
from ri.revalidate import IncompleteLedgerError, RevalidationEngine

_REPO_ROOT = Path(__file__).resolve().parent.parent
_GRAPH = _REPO_ROOT / "graphify-runtime-recon" / "output" / "graphify-out" / "graph.json"
_MANIFEST = _REPO_ROOT / "graphify-runtime-recon" / "output" / "graphify-out" / "manifest.json"

_EXPECTED_EIDS = {
    "sample_inventoryservice_check_stock:calls:sample2_record_event",
    "sample:imports_from:sample2",
    "sample_inventoryservice:uses:sample2_warehouse",
}


@pytest.fixture(scope="module")
def adapter() -> GraphifyAdapter:
    return GraphifyAdapter(_GRAPH, _MANIFEST, require_raw=False)


def test_t0_default_adapter_rejects_legacy_clustered_fixture():
    """Fail-closed guarantee: default GraphifyAdapter(require_raw=True) rejects clustered graphs."""
    with pytest.raises(RepresentationContractError):
        GraphifyAdapter(_GRAPH, _MANIFEST).load()


@pytest.fixture(scope="module")
def baseline_assertions(adapter: GraphifyAdapter) -> list[Assertion]:
    return adapter.load()


@pytest.fixture
def bootstrapped_system(baseline_assertions: list[Assertion]):
    """Return a freshly bootstrapped (dag, ledger, engine) triple."""
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)
    engine.bootstrap(baseline_assertions)
    return dag, ledger, engine


# ===========================================================================
# 1. GraphifyAdapter Tests
# ===========================================================================

def test_t1_adapter_returns_assertions(baseline_assertions):
    assert len(baseline_assertions) == 22, (
        f"Expected exactly 22 assertions from baseline fixture, got {len(baseline_assertions)}"
    )


def test_t2_component_assertions_well_formed(baseline_assertions):
    components = [a for a in baseline_assertions if a.kind == "component"]
    assert len(components) > 0
    for a in components:
        assert a.predicate == "exists", f"Component predicate must be 'exists', got {a.predicate!r}"
        assert a.subject_id, "subject_id must not be empty"
        assert a.label, "label must not be empty"


def test_t3_known_dependency_edges_present(baseline_assertions):
    eids = {a.evidence_id for a in baseline_assertions}
    for expected in _EXPECTED_EIDS:
        assert expected in eids, f"Expected evidence_id {expected!r} not found in fixture"


def test_t4_deterministic_ordering(adapter):
    load1 = adapter.load()
    load2 = adapter.load()
    assert [a.evidence_id for a in load1] == [a.evidence_id for a in load2]


def test_t5_file_hash_from_manifest(adapter):
    h = adapter.file_hash("sample2.py")
    assert h is not None, "Expected ast_hash for sample2.py from manifest.json"
    assert len(h) == 32, f"Expected 32-char MD5 hex hash, got {h!r}"


def test_t6_structural_changed_nodes(adapter):
    adapter.load()
    nodes = adapter.structural_changed_nodes("sample2.py")
    assert len(nodes) > 0
    for nid in nodes:
        assert "sample2" in nid.lower()


# ===========================================================================
# 2. BeliefDAG & Dependency Indexing Tests
# ===========================================================================

def test_t7_bootstrap_all_current(bootstrapped_system):
    dag, _ledger, _engine = bootstrapped_system
    stats = dag.stats()
    assert stats["total"] == 22
    assert stats["current"] == 22
    assert stats["stale"] == 0
    assert stats["invalidated"] == 0


def test_t8_beliefs_depending_on_direct(bootstrapped_system):
    dag, _ledger, _engine = bootstrapped_system
    target_eid = "sample_inventoryservice:exists"
    dependent = dag.beliefs_depending_on(target_eid)
    assert len(dependent) == 1
    assert dependent[0].belief_id == "component:sample_inventoryservice"


def test_t9_dependency_index_cleanup_on_evidence_set_change():
    """Ensure the dependency index is cleaned up when a belief's evidence set changes."""
    dag = BeliefDAG()
    b1 = Belief(
        belief_id="belief:alpha",
        description="Alpha belief",
        confidence=1.0,
        evidence_ids=frozenset({"eid:1", "eid:2"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    dag.add_belief(b1)
    assert len(dag.beliefs_depending_on("eid:1")) == 1
    assert len(dag.beliefs_depending_on("eid:2")) == 1

    # Update belief: replace eid:2 with eid:3
    b1_updated = Belief(
        belief_id="belief:alpha",
        description="Alpha belief updated",
        confidence=1.0,
        evidence_ids=frozenset({"eid:1", "eid:3"}),
        valid_from="2026-10-02T00:00:00+00:00",
    )
    dag.add_belief(b1_updated)

    # eid:1 still depends on belief:alpha
    assert len(dag.beliefs_depending_on("eid:1")) == 1
    # eid:2 MUST NO LONGER map to belief:alpha
    assert len(dag.beliefs_depending_on("eid:2")) == 0, (
        "Obsolete evidence eid:2 was not cleaned up from dependency index"
    )
    # eid:3 now maps to belief:alpha
    assert len(dag.beliefs_depending_on("eid:3")) == 1


def test_t10_transitive_derived_belief_propagation():
    """Test propagation across derived belief-to-belief dependencies."""
    dag = BeliefDAG()
    # Base belief supported by direct evidence
    base = Belief(
        belief_id="belief:warehouse_service",
        description="Warehouse service exists",
        confidence=1.0,
        evidence_ids=frozenset({"evidence:warehouse:exists"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    # Derived architectural belief depending on base belief
    derived = Belief(
        belief_id="belief:inventory_architecture_healthy",
        description="Inventory architecture is healthy",
        confidence=0.95,
        parent_belief_ids=frozenset({"belief:warehouse_service"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    # Second-tier derived belief
    derived_tier2 = Belief(
        belief_id="belief:system_resilient",
        description="Overall system is resilient",
        confidence=0.90,
        parent_belief_ids=frozenset({"belief:inventory_architecture_healthy"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )

    dag.add_belief(base)
    dag.add_belief(derived)
    dag.add_belief(derived_tier2)

    # Verify direct parent-child registration
    assert len(dag.derived_beliefs_for("belief:warehouse_service")) == 1
    assert dag.derived_beliefs_for("belief:warehouse_service")[0].belief_id == "belief:inventory_architecture_healthy"

    # Verify transitive dependent walk
    transitive = dag.transitive_dependent_beliefs({"belief:warehouse_service"})
    transitive_ids = [b.belief_id for b in transitive]
    assert transitive_ids == [
        "belief:inventory_architecture_healthy",
        "belief:system_resilient",
    ], f"Expected 2 transitive derived beliefs in topological order, got {transitive_ids}"


# ===========================================================================
# 3. State Reconciliation & Real Evidence Changes
# ===========================================================================

def test_t11_genuine_evidence_change_reconciliation(bootstrapped_system, baseline_assertions):
    """Establish a real evidence-change test with 1 changed, 1 removed, 1 added assertion,
    and independently defined expected affected and unaffected sets.
    """
    dag, ledger, engine = bootstrapped_system

    removed_eid = "sample2_warehouse_decrement:calls:sample2_warehouse_available"
    changed_eid = "sample2_warehouse_available:exists"

    # Construct genuine post-change assertion set
    post_change: list[Assertion] = []
    for a in baseline_assertions:
        if a.evidence_id == removed_eid:
            continue  # simulate removal
        elif a.evidence_id == changed_eid:
            # simulate change
            post_change.append(
                Assertion(
                    subject_id=a.subject_id,
                    label=".available(sku: str, count: int)",
                    source_file=a.source_file,
                    kind=a.kind,
                    predicate=a.predicate,
                )
            )
        else:
            post_change.append(a)

    # Simulate added assertion
    added_assertion = Assertion(
        subject_id="sample2_warehouse_audit",
        label=".audit()",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    post_change.append(added_assertion)

    # Independent ground-truth expectations
    expected_affected = {
        "component:sample2_warehouse_available",
        "dependency:sample2_warehouse_decrement:calls:sample2_warehouse_available",
        "component:sample2_warehouse_audit",
    }
    all_original_bids = {b.belief_id for b in dag.all_beliefs()}
    expected_unaffected = all_original_bids - expected_affected

    # Run revalidation scoped to sample2.py
    report = engine.revalidate("sample2.py", post_change)

    # Assert exact affected and unaffected sets
    assert report.affected_belief_ids == expected_affected, (
        f"Affected set mismatch: expected {expected_affected}, got {report.affected_belief_ids}"
    )
    assert report.unaffected_belief_ids == expected_unaffected, (
        f"Unaffected set mismatch: expected {expected_unaffected}, got {report.unaffected_belief_ids}"
    )

    # Assert counts
    assert report.revalidated_count == 1  # changed assertion
    assert report.invalidated_count == 1  # removed assertion
    assert report.added_count == 1        # added assertion
    assert report.avoided_count == 20     # 20 untouched assertions (22 baseline - 2 affected baseline)
    assert report.total_beliefs == 23     # 22 baseline + 1 added

    # Assert final belief statuses in DAG
    assert dag.get_belief("component:sample2_warehouse_available").status == "CURRENT"
    assert dag.get_belief("component:sample2_warehouse_available").description.startswith("Component '.available(sku: str, count: int)'")
    assert dag.get_belief("dependency:sample2_warehouse_decrement:calls:sample2_warehouse_available").status == "INVALIDATED"
    assert dag.get_belief("component:sample2_warehouse_audit").status == "CURRENT"

    for bid in expected_unaffected:
        assert dag.get_belief(bid).status == "CURRENT"

    # Assert ledger history
    hist_changed = ledger.history("component:sample2_warehouse_available")
    assert len(hist_changed) == 2
    assert hist_changed[0]["system_to"] is not None  # prior record closed
    assert hist_changed[1]["system_to"] is None      # current record open

    hist_removed = ledger.history("dependency:sample2_warehouse_decrement:calls:sample2_warehouse_available")
    assert len(hist_removed) == 2
    assert hist_removed[0]["system_to"] is not None
    assert hist_removed[1]["status"] == "INVALIDATED"
    assert hist_removed[1]["valid_to"] is None   # no domain cutoff supplied


def test_t12_identical_evidence_no_recomputation(bootstrapped_system, baseline_assertions):
    """When revalidating with identical evidence, 0 beliefs are affected and all are avoided.
    Proves revalidation is NOT merely filtering on source_file membership.
    """
    _dag, _ledger, engine = bootstrapped_system
    report = engine.revalidate("sample2.py", baseline_assertions)

    assert report.affected_belief_ids == set()
    assert report.revalidated_count == 0
    assert report.invalidated_count == 0
    assert report.added_count == 0
    assert report.avoided_count == 22
    assert report.total_beliefs == 22


def test_t13_removed_evidence_leaves_no_stale_current_belief(bootstrapped_system, baseline_assertions):
    """Ensure removed evidence does not leave a stale CURRENT record."""
    dag, ledger, engine = bootstrapped_system
    removed_eid = "sample2_warehouse_init:exists"
    post_change = [a for a in baseline_assertions if a.evidence_id != removed_eid]

    report = engine.revalidate("sample2.py", post_change)
    target_bid = "component:sample2_warehouse_init"

    assert target_bid in report.affected_belief_ids
    assert dag.get_belief(target_bid).status == "INVALIDATED"

    # Verify open ledger records do NOT contain this belief with status CURRENT
    current_records = ledger.current_beliefs()
    open_bids_current = {
        row["belief_id"]: row["status"]
        for row in current_records
    }
    # It must be marked INVALIDATED in open records, never CURRENT
    assert open_bids_current.get(target_bid) == "INVALIDATED"


def test_t14_added_evidence_represented_in_updated_state(bootstrapped_system, baseline_assertions):
    """Ensure newly added assertions are represented in the updated state."""
    dag, ledger, engine = bootstrapped_system
    new_assertion = Assertion(
        subject_id="sample2_payment_gateway",
        label="PaymentGateway",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    post_change = list(baseline_assertions) + [new_assertion]

    report = engine.revalidate("sample2.py", post_change)
    new_bid = "component:sample2_payment_gateway"

    assert new_bid in report.affected_belief_ids
    assert dag.get_belief(new_bid) is not None
    assert dag.get_belief(new_bid).status == "CURRENT"

    # Present in current open ledger records
    current_bids = {row["belief_id"] for row in ledger.current_beliefs() if row["status"] == "CURRENT"}
    assert new_bid in current_bids


# ===========================================================================
# 4. Bitemporal Ledger Correctness Tests
# ===========================================================================

def test_t15_ledger_upsert_closes_previous():
    ledger = BitemporalLedger()
    b1 = Belief(
        belief_id="test:belief",
        description="first version",
        confidence=1.0,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    ledger.upsert(b1)
    rows1 = ledger.current_beliefs()
    assert len(rows1) == 1

    b2 = Belief(
        belief_id="test:belief",
        description="second version",
        confidence=0.9,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-02T00:00:00+00:00",
    )
    ledger.upsert(b2)
    current = ledger.current_beliefs()
    assert len(current) == 1
    assert current[0]["description"] == "second version"

    history = ledger.history("test:belief")
    assert len(history) == 2
    assert history[0]["system_to"] is not None
    assert history[1]["system_to"] is None
    # Strict ordering: v1.system_from < v2.system_from
    assert history[0]["system_from"] < history[1]["system_from"]


def test_t16_ledger_as_of_system_time_query():
    """Test queries for recorded state at a prior system time."""
    ledger = BitemporalLedger()
    b1 = Belief(
        belief_id="test:ledger:time",
        description="recorded at T1",
        confidence=1.0,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-01T00:00:00+00:00",
        system_from="2026-10-01T12:00:00+00:00",
    )
    ledger.upsert(b1)

    # Simulate advancing system time
    b2 = Belief(
        belief_id="test:ledger:time",
        description="recorded at T2",
        confidence=0.8,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-01T00:00:00+00:00",
        system_from="2026-10-05T12:00:00+00:00",
    )
    ledger.upsert(b2)

    # Query as of T1 (e.g. 2026-10-02T00:00:00+00:00)
    past_records = ledger.as_of_system_time("2026-10-02T00:00:00+00:00")
    matching_past = [r for r in past_records if r["belief_id"] == "test:ledger:time"]
    assert len(matching_past) == 1
    assert matching_past[0]["description"] == "recorded at T1"

    # Query as of current time (after T2)
    now_records = ledger.as_of_system_time("2026-10-06T00:00:00+00:00")
    matching_now = [r for r in now_records if r["belief_id"] == "test:ledger:time"]
    assert len(matching_now) == 1
    assert matching_now[0]["description"] == "recorded at T2"


def test_t17_ledger_valid_time_interval_and_retraction():
    """Test valid-time interval behavior and evidence retraction."""
    ledger = BitemporalLedger()
    b = Belief(
        belief_id="test:valid:time",
        description="Valid in October",
        confidence=1.0,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-01T00:00:00+00:00",
        valid_to="2026-10-31T23:59:59+00:00",
    )
    ledger.upsert(b)

    # Query within valid interval
    valid_mid = ledger.as_of_valid_time("2026-10-15T00:00:00+00:00")
    assert any(r["belief_id"] == "test:valid:time" for r in valid_mid)

    # Query after valid interval
    valid_after = ledger.as_of_valid_time("2026-11-01T00:00:00+00:00")
    assert not any(r["belief_id"] == "test:valid:time" for r in valid_after)

    # Test retraction
    ledger.retract("test:valid:time", valid_to="2026-10-10T00:00:00+00:00")
    hist = ledger.history("test:valid:time")
    assert len(hist) == 2
    assert hist[1]["status"] == "INVALIDATED"
    assert hist[1]["valid_to"] == "2026-10-10T00:00:00+00:00"

    # After retraction, querying at 2026-10-12 returns not valid
    valid_post_retract = ledger.as_of_valid_time("2026-10-12T00:00:00+00:00")
    assert not any(r["belief_id"] == "test:valid:time" for r in valid_post_retract)


def test_t18_unique_current_index_prevents_overlapping_current_records():
    """Verify that SQLite partial unique index prevents duplicate open records."""
    ledger = BitemporalLedger()
    b1 = Belief(
        belief_id="test:unique",
        description="First",
        confidence=1.0,
        evidence_ids=frozenset({"e1"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    ledger.upsert(b1)

    # Directly attempt to insert a second open record bypassing upsert closure
    with pytest.raises(sqlite3.IntegrityError):
        with ledger._con:
            ledger._con.execute(
                "INSERT INTO beliefs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    "test:unique",
                    "Duplicate open record",
                    1.0,
                    '["e1"]',
                    "2026-10-01T00:00:00+00:00",
                    None,
                    "2026-10-02T00:00:00+00:00",
                    None,  # system_to IS NULL -> triggers UNIQUE index violation
                    "CURRENT",
                    '[]',
                ),
            )


def test_t19_bitemporal_ledger_spelling_alias():
    """Verify BitemporalLedger and backward-compatibility alias BitemoralLedger."""
    l1 = BitemporalLedger()
    l2 = BitemoralLedger()
    assert isinstance(l1, BitemporalLedger)
    assert isinstance(l2, BitemporalLedger)
    assert BitemoralLedger is BitemporalLedger


def test_t20_engine_last_system_time_property():
    """Verify public last_system_time property on RevalidationEngine:
    None pre-bootstrap, valid ISO timestamp post-bootstrap and post-revalidation.
    """
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    # Pre-bootstrap: honestly represented as None
    assert engine.last_system_time is None

    # Post-bootstrap: valid ISO timestamp
    base = Assertion(
        subject_id="sample2_warehouse",
        label="Warehouse",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    engine.bootstrap([base])
    t_boot = engine.last_system_time
    assert t_boot is not None
    assert len(t_boot) >= 20  # ISO-8601 string

    # Post-revalidation: monotonic advancement
    report = engine.revalidate("sample2.py", [base])
    t_reval = engine.last_system_time
    assert t_reval is not None
    assert t_reval >= t_boot


def test_t21_structural_changed_nodes_requires_prior_load():
    """Verify that calling structural_changed_nodes() before load()
    explicitly raises RuntimeError rather than returning an uninitialized empty list.
    """
    unloaded_adapter = GraphifyAdapter(_GRAPH, _MANIFEST, require_raw=False)
    with pytest.raises(RuntimeError, match="must be called before querying"):
        unloaded_adapter.structural_changed_nodes("sample2.py")

    # Succeeds once loaded
    unloaded_adapter.load()
    nodes = unloaded_adapter.structural_changed_nodes("sample2.py")
    assert len(nodes) > 0


def test_t22_engine_transitive_propagation_changed_and_removed_evidence():
    """Verify engine-level transitive propagation across three belief tiers:
    Base belief (Tier 1) -> Derived belief (Tier 2) -> Derived belief (Tier 3).
    Tests both changed-evidence propagation and removed-evidence invalidation,
    checking affected sets, DAG statuses, ledger records, and historical rewind.
    """
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    # 1. Tier 1: Base structural assertion
    base = Assertion(
        subject_id="sample2_warehouse",
        label="Warehouse",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    engine.bootstrap([base])
    t_boot = engine.last_system_time

    # 2. Tier 2: Derived architectural belief depending on Tier 1
    b_tier2 = Belief(
        belief_id="belief:inventory_architecture_healthy",
        description="Inventory architecture is healthy",
        confidence=0.95,
        parent_belief_ids=frozenset({"component:sample2_warehouse"}),
        valid_from=t_boot,
    )
    dag.add_belief(b_tier2)
    ledger.upsert(b_tier2, system_time=t_boot)

    # 3. Tier 3: Derived resilience belief depending on Tier 2
    b_tier3 = Belief(
        belief_id="belief:system_resilient",
        description="Overall system is resilient",
        confidence=0.90,
        parent_belief_ids=frozenset({"belief:inventory_architecture_healthy"}),
        valid_from=t_boot,
    )
    dag.add_belief(b_tier3)
    ledger.upsert(b_tier3, system_time=t_boot)

    expected_3tier_ids = {
        "component:sample2_warehouse",
        "belief:inventory_architecture_healthy",
        "belief:system_resilient",
    }

    # Verify initial bootstrap state
    assert len(ledger.current_beliefs()) == 3
    for bid in expected_3tier_ids:
        assert dag.get_belief(bid).status == "CURRENT"

    # --- CASE A: CHANGED EVIDENCE PROPAGATION ---
    mutated_base = Assertion(
        subject_id="sample2_warehouse",
        label="WarehouseV2",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    report_changed = engine.revalidate("sample2.py", [mutated_base])

    # All three tiers must be affected in the engine report
    assert report_changed.affected_belief_ids == expected_3tier_ids
    assert report_changed.revalidated_count == 3
    assert report_changed.invalidated_count == 0

    # Direct evidence was re-evaluated. The derived tiers need review.
    base_belief_id = "component:sample2_warehouse"
    assert dag.get_belief(base_belief_id).status == "CURRENT"
    for bid in expected_3tier_ids - {base_belief_id}:
        assert dag.get_belief(bid).status == "STALE"

    # In ledger, each of the 3 beliefs must have exactly 2 versions (prior closed, current open)
    for bid in expected_3tier_ids:
        hist = ledger.history(bid)
        assert len(hist) == 2, f"Expected 2 ledger versions for {bid}, got {len(hist)}"
        assert hist[0]["system_to"] is not None  # prior record closed
        assert hist[1]["system_to"] is None      # current record open

    # Historical query at t_boot returns the original baseline versions for all 3 beliefs
    rewind_rows = ledger.as_of_system_time(t_boot)
    rewind_bids = {r["belief_id"]: r["description"] for r in rewind_rows}
    assert "Component 'Warehouse' exists in sample2.py" in rewind_bids["component:sample2_warehouse"]
    assert rewind_bids["belief:inventory_architecture_healthy"] == "Inventory architecture is healthy"
    assert rewind_bids["belief:system_resilient"] == "Overall system is resilient"

    # --- CASE B: REMOVED EVIDENCE INVALIDATION ---
    report_removed = engine.revalidate("sample2.py", [])

    # All three tiers must be affected and invalidated
    assert report_removed.affected_belief_ids == expected_3tier_ids
    assert report_removed.invalidated_count == 3

    # All three tiers must be INVALIDATED in the DAG
    for bid in expected_3tier_ids:
        assert dag.get_belief(bid).status == "INVALIDATED"
        assert dag.get_belief(bid).valid_to is None

    # Open ledger records must contain zero CURRENT records for these beliefs
    open_records = ledger.current_beliefs()
    open_statuses = {r["belief_id"]: r["status"] for r in open_records}
    for bid in expected_3tier_ids:
        assert open_statuses[bid] == "INVALIDATED"


# ===========================================================================
# 5. Persistence, Atomicity & Resilience Tests (T23 - T29)
# ===========================================================================

def test_t23_cold_restart_from_disk_ledger(tmp_path, baseline_assertions):
    """Verify complete cold-restart reconstruction:
    Rebuilds BeliefDAG, dependency indexes, active assertions, and monotonic clock
    from a closed SQLite database file on disk.
    """
    db_file = tmp_path / "test_ri_cold_restart.db"
    ledger = BitemporalLedger(db_file)
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)
    engine.bootstrap(baseline_assertions)

    # Apply 1 controlled mutation
    removed_eid = "sample2_warehouse_decrement:calls:sample2_warehouse_available"
    changed_eid = "sample2_warehouse_available:exists"
    post_change = []
    for a in baseline_assertions:
        if a.evidence_id == removed_eid:
            continue
        elif a.evidence_id == changed_eid:
            post_change.append(
                Assertion(
                    subject_id=a.subject_id,
                    label=".available(sku: str, count: int)",
                    source_file=a.source_file,
                    kind=a.kind,
                    predicate=a.predicate,
                )
            )
        else:
            post_change.append(a)

    added_assertion = Assertion(
        subject_id="sample2_warehouse_audit",
        label=".audit()",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    post_change.append(added_assertion)

    report = engine.revalidate("sample2.py", post_change)
    assert report.total_beliefs == 23
    assert report.avoided_count == 20
    t_before_close = engine.last_system_time

    # Close connection and destroy in-memory objects
    ledger.close()
    del engine, dag, ledger

    # Cold restart: instantiate fresh objects pointing to the existing file
    reopened_ledger = BitemporalLedger(db_file)
    reopened_dag = BeliefDAG()
    reopened_engine = RevalidationEngine(reopened_dag, reopened_ledger)
    reopened_engine.load_from_ledger()

    # 1. BeliefDAG reconstructed
    stats = reopened_dag.stats()
    assert stats["total"] == 23
    assert stats["current"] == 22
    assert stats["invalidated"] == 1

    # 2. Dependency index reconstructed
    dep_available = reopened_dag.beliefs_depending_on("sample2_warehouse_available:exists")
    assert len(dep_available) == 1
    assert dep_available[0].belief_id == "component:sample2_warehouse_available"

    # 3. Active assertions reconstructed
    assert len(reopened_engine.current_assertions) == 22  # 22 baseline - 1 removed + 1 added
    assert "sample2_warehouse_audit:exists" in reopened_engine.current_assertions
    assert removed_eid not in reopened_engine.current_assertions

    # 4. Monotonic clock continuity
    assert reopened_engine.last_system_time == t_before_close

    # 5. Subsequent reconciliation works immediately with identical evidence
    report_subsequent = reopened_engine.revalidate("sample2.py", post_change)
    assert report_subsequent.affected_belief_ids == set()
    assert report_subsequent.avoided_count == 23

    reopened_ledger.close()


def test_t24_reconciliation_transaction_atomicity_and_rollback(bootstrapped_system, baseline_assertions, monkeypatch):
    """Verify that a failure during database writes rolls back the entire batch:
    SQLite database has zero partial writes, and in-memory state is preserved untouched.
    """
    dag, ledger, engine = bootstrapped_system

    pre_beliefs = ledger.current_beliefs()
    pre_assertions = engine.current_assertions
    pre_stats = dag.stats()

    # Construct mutation
    post_change = [
        a for a in baseline_assertions
        if a.evidence_id != "sample2_warehouse_decrement:calls:sample2_warehouse_available"
    ]

    # Monkeypatch ledger.upsert to fail on the second call during reconciliation
    real_upsert = ledger.upsert
    call_count = 0

    def failing_upsert(belief, system_time=None):
        nonlocal call_count
        call_count += 1
        if call_count >= 1:
            raise sqlite3.OperationalError("Simulated database write error")
        return real_upsert(belief, system_time)

    monkeypatch.setattr(ledger, "upsert", failing_upsert)

    with pytest.raises(sqlite3.OperationalError, match="Simulated database write error"):
        engine.revalidate("sample2.py", post_change)

    # 1. Database rollback verified: active beliefs and assertions unchanged
    post_beliefs = ledger.current_beliefs()
    assert len(post_beliefs) == len(pre_beliefs)
    post_raw_assertions = ledger.all_assertions()
    assert len(post_raw_assertions) == len(pre_assertions)

    # 2. In-memory DAG and assertions untouched
    assert dag.stats() == pre_stats
    assert engine.current_assertions == pre_assertions

    # 3. Un-patch and verify subsequent normal reconciliation succeeds cleanly
    monkeypatch.undo()
    report = engine.revalidate("sample2.py", post_change)
    assert report.invalidated_count == 1
    assert report.total_beliefs == 22


def test_t25_nested_transaction_rollback_only_after_inner_failure():
    """Verify that if an inner operation fails inside a nested transaction,
    the transaction is marked rollback-only and commits are aborted even if
    outer application code swallows the inner exception.
    """
    ledger = BitemporalLedger()
    b_outer = Belief(
        belief_id="belief:outer",
        description="Outer belief",
        confidence=1.0,
        evidence_ids=frozenset({"e:outer"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    b_inner = Belief(
        belief_id="belief:inner",
        description="Inner belief",
        confidence=1.0,
        evidence_ids=frozenset({"e:inner"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )

    with pytest.raises(RuntimeError, match="Transaction marked as rollback-only"):
        with ledger.transaction():
            ledger.upsert(b_outer)
            try:
                with ledger.transaction():
                    ledger.upsert(b_inner)
                    raise ValueError("Simulated inner operation failure")
            except ValueError:
                # Outer application code swallows the inner exception
                pass
            # Outer block attempts to exit normally -> MUST abort with rollback

    # Verify zero records were committed
    assert len(ledger.current_beliefs()) == 0
    assert len(ledger._con.execute("SELECT * FROM beliefs").fetchall()) == 0


def test_t26_reconciliation_index_failure_is_atomic(bootstrapped_system, baseline_assertions, monkeypatch):
    """Inject an index failure after SQL writes. Failed changes stay unpublished."""
    dag, ledger, engine = bootstrapped_system
    initial_time = engine.last_system_time
    previous_assertions = engine.current_assertions
    added = Assertion(
        subject_id="sample2_temp_comp",
        label="TempComp",
        source_file="sample2.py",
        kind="component",
        predicate="exists",
    )
    updated = [*baseline_assertions, added]

    def fail_staging(updates):
        assert ledger._con.in_transaction
        assert added in ledger.all_assertions()
        assert dag.get_belief("component:sample2_temp_comp") is None
        raise RuntimeError("Simulated memory indexing error")

    with monkeypatch.context() as failing:
        failing.setattr(dag, "stage_updates", fail_staging)
        with pytest.raises(RuntimeError, match="Simulated memory indexing error"):
            engine.revalidate("sample2.py", updated)

    assert added not in ledger.all_assertions()
    assert ledger.history("component:sample2_temp_comp") == []
    assert dag.get_belief("component:sample2_temp_comp") is None
    assert engine.current_assertions == previous_assertions
    assert engine.last_system_time == initial_time
    assert engine.degraded is False

    result = engine.revalidate("sample2.py", updated)
    assert result.added_count == 1
    assert added in ledger.all_assertions()
    assert dag.get_belief("component:sample2_temp_comp").status == "CURRENT"


def test_t27_repeated_sequential_reconciliations(bootstrapped_system, baseline_assertions):
    """Verify repeated sequential reconciliations:
    Maintains clean 3-version history chains, monotonic timestamps,
    and accurate point-in-time historical queries across runs.
    """
    _dag, ledger, engine = bootstrapped_system
    t_boot = engine.last_system_time

    # Run 1: Update available method at valid_time T1
    v_time_1 = "2026-10-10T10:00:00+00:00"
    mut_1 = [
        Assertion(
            subject_id=a.subject_id,
            label=".available(sku: str)" if a.evidence_id == "sample2_warehouse_available:exists" else a.label,
            source_file=a.source_file,
            kind=a.kind,
            predicate=a.predicate,
        )
        for a in baseline_assertions
    ]
    report_1 = engine.revalidate("sample2.py", mut_1, valid_time=v_time_1)
    assert report_1.revalidated_count == 1
    t_run1 = engine.last_system_time
    assert t_run1 > t_boot

    # Run 2: Update available method again at valid_time T2
    v_time_2 = "2026-10-11T10:00:00+00:00"
    mut_2 = [
        Assertion(
            subject_id=a.subject_id,
            label=".available(sku: str, count: int)" if a.evidence_id == "sample2_warehouse_available:exists" else a.label,
            source_file=a.source_file,
            kind=a.kind,
            predicate=a.predicate,
        )
        for a in baseline_assertions
    ]
    report_2 = engine.revalidate("sample2.py", mut_2, valid_time=v_time_2)
    assert report_2.revalidated_count == 1
    t_run2 = engine.last_system_time
    assert t_run2 > t_run1

    # Verify 3-version history chain
    hist = ledger.history("component:sample2_warehouse_available")
    assert len(hist) == 3
    # Version 1 (Baseline)
    assert hist[0]["system_to"] <= hist[1]["system_from"]
    assert hist[0]["valid_to"] is None
    assert ".available()" in hist[0]["description"]
    # Version 2 (Run 1)
    assert hist[1]["system_to"] <= hist[2]["system_from"]
    assert hist[1]["valid_to"] is None
    assert ".available(sku: str)" in hist[1]["description"]
    # Version 3 (Run 2)
    assert hist[2]["system_to"] is None
    assert hist[2]["valid_to"] is None
    assert ".available(sku: str, count: int)" in hist[2]["description"]

    # Point-in-time system queries
    rewind_boot = ledger.as_of_system_time(t_boot)
    avail_boot = next(r for r in rewind_boot if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available()" in avail_boot["description"]

    rewind_run1 = ledger.as_of_system_time(t_run1)
    avail_run1 = next(r for r in rewind_run1 if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available(sku: str)" in avail_run1["description"]

    current_records = ledger.current_beliefs()
    avail_cur = next(r for r in current_records if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available(sku: str, count: int)" in avail_cur["description"]


def test_t28_cross_file_dependency_invalidation_semantics(bootstrapped_system, baseline_assertions):
    """Verify cross-file dependency semantics during scoped reconciliation:
    1. If target symbol in sample2.py is removed, caller dependency edge in sample.py is invalidated.
    2. If target symbol in sample2.py merely changes metadata, caller dependency edge in sample.py remains CURRENT.
    """
    dag, _ledger, engine = bootstrapped_system

    target_eid = "sample2_record_event:exists"
    caller_edge_bid = "dependency:sample_inventoryservice_check_stock:calls:sample2_record_event"
    sibling_edge_bid = "dependency:sample_inventoryservice:uses:sample2_warehouse"

    # Confirm initial states
    assert dag.get_belief("component:sample2_record_event").status == "CURRENT"
    assert dag.get_belief(caller_edge_bid).status == "CURRENT"
    assert dag.get_belief(sibling_edge_bid).status == "CURRENT"

    # Remove target component in sample2.py
    post_change = [a for a in baseline_assertions if a.evidence_id != target_eid]
    report = engine.revalidate("sample2.py", post_change)

    # 1. Target component invalidated
    assert "component:sample2_record_event" in report.affected_belief_ids
    assert dag.get_belief("component:sample2_record_event").status == "INVALIDATED"

    # 2. Caller edge originating in sample.py is invalidated
    assert caller_edge_bid in report.affected_belief_ids
    assert dag.get_belief(caller_edge_bid).status == "INVALIDATED"
    assert "target component 'sample2_record_event' removed" in dag.get_belief(caller_edge_bid).description

    # 3. Sibling edge calling warehouse (not removed) remains strictly CURRENT
    assert sibling_edge_bid not in report.affected_belief_ids
    assert dag.get_belief(sibling_edge_bid).status == "CURRENT"

    # 4. Now test metadata change on warehouse: caller edge should NOT be invalidated
    change_warehouse = [
        Assertion(
            subject_id=a.subject_id,
            label="WarehouseAdvanced" if a.evidence_id == "sample2_warehouse:exists" else a.label,
            source_file=a.source_file,
            kind=a.kind,
            predicate=a.predicate,
        )
        for a in post_change
    ]
    report_warehouse = engine.revalidate("sample2.py", change_warehouse)
    assert "component:sample2_warehouse" in report_warehouse.affected_belief_ids
    # Sibling edge still valid and CURRENT
    assert sibling_edge_bid not in report_warehouse.affected_belief_ids
    assert dag.get_belief(sibling_edge_bid).status == "CURRENT"


def test_t29_incomplete_legacy_ledger_raises_error():
    """Verify that opening a legacy or incomplete ledger lacking assertion records
    raises IncompleteLedgerError rather than silently fabricating missing evidence.
    """
    ledger = BitemporalLedger()
    b = Belief(
        belief_id="belief:legacy",
        description="Legacy belief without assertions table entry",
        confidence=1.0,
        evidence_ids=frozenset({"e:legacy"}),
        valid_from="2026-10-01T00:00:00+00:00",
    )
    ledger.upsert(b)

    engine = RevalidationEngine(BeliefDAG(), ledger)

    # Must raise IncompleteLedgerError by default
    with pytest.raises(IncompleteLedgerError, match="no structured assertion records"):
        engine.load_from_ledger()

    # Opt-in allow_incomplete loads DAG for inspection only
    engine.load_from_ledger(allow_incomplete=True)
    assert engine._dag.get_belief("belief:legacy") is not None
    assert len(engine.current_assertions) == 0


def test_t30_bootstrap_transaction_atomicity_and_rollback(baseline_assertions, monkeypatch):
    """Verify that a database failure during bootstrap rolls back atomically:
    1. Zero records are committed in SQLite beliefs or assertions tables.
    2. In-memory DAG and current_assertions remain completely empty.
    3. last_system_time remains None.
    """
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    assert engine.last_system_time is None
    assert len(engine.current_assertions) == 0
    assert len(dag.all_beliefs()) == 0

    real_upsert = ledger.upsert
    call_count = 0

    def fail_on_fifth_upsert(belief, system_time=None):
        nonlocal call_count
        call_count += 1
        if call_count >= 5:
            raise sqlite3.OperationalError("Simulated database write failure during bootstrap")
        return real_upsert(belief, system_time)

    monkeypatch.setattr(ledger, "upsert", fail_on_fifth_upsert)

    with pytest.raises(sqlite3.OperationalError, match="Simulated database write failure"):
        engine.bootstrap(baseline_assertions)

    # 1. SQLite database has 0 rows
    assert len(ledger._con.execute("SELECT * FROM beliefs").fetchall()) == 0
    assert len(ledger._con.execute("SELECT * FROM assertions").fetchall()) == 0

    # 2. In-memory state remains clean
    assert len(dag.all_beliefs()) == 0
    assert len(engine.current_assertions) == 0
    assert engine.last_system_time is None
    assert engine.degraded is False

    # 3. Subsequent unpatched bootstrap succeeds cleanly
    monkeypatch.undo()
    engine.bootstrap(baseline_assertions)
    assert len(dag.all_beliefs()) == len(baseline_assertions)
    assert len(engine.current_assertions) == len(baseline_assertions)
    assert engine.last_system_time is not None


def test_t31_bootstrap_index_staging_failure_rolls_back(baseline_assertions, monkeypatch):
    """An index staging error rolls back assertions, beliefs and initialization."""
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    def fail_staging(updates):
        assert ledger._con.in_transaction
        assert ledger.current_beliefs()
        raise RuntimeError("Simulated failure while staging indexes")

    with monkeypatch.context() as failing:
        failing.setattr(dag, "stage_updates", fail_staging)
        with pytest.raises(RuntimeError, match="Simulated failure"):
            engine.bootstrap(baseline_assertions)

    assert ledger.current_beliefs() == []
    assert ledger.all_assertions() == []
    assert ledger.last_recorded_time() is None
    assert dag.all_beliefs() == []
    assert engine.current_assertions == {}
    assert engine.last_system_time is None
    assert engine.degraded is False

    engine.bootstrap(baseline_assertions)
    assert len(dag.all_beliefs()) == len(baseline_assertions)
    assert len(engine.current_assertions) == len(baseline_assertions)


def test_t32_bootstrap_initialization_only_precondition(baseline_assertions):
    """Verify that bootstrap() is strictly first-initialization-only:
    1. A second bootstrap call on an already-bootstrapped engine raises RuntimeError.
    2. Calling bootstrap on a new engine pointing to an already-populated ledger raises RuntimeError.
    3. Neither in-memory DAG nor SQLite ledger is modified or corrupted by the blocked calls.
    4. State is updated via revalidate() or restored via load_from_ledger().
    """
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    # 1. First bootstrap succeeds
    engine.bootstrap(baseline_assertions)
    assert len(dag.all_beliefs()) == len(baseline_assertions)
    assert len(engine.current_assertions) == len(baseline_assertions)
    assert len(ledger.current_beliefs()) == len(baseline_assertions)

    # 2. Repeated bootstrap on same engine is blocked
    with pytest.raises(RuntimeError, match="Engine is already bootstrapped"):
        engine.bootstrap(baseline_assertions[:5])

    # In-memory and ledger counts remain full
    assert len(dag.all_beliefs()) == len(baseline_assertions)
    assert len(engine.current_assertions) == len(baseline_assertions)
    assert len(ledger.current_beliefs()) == len(baseline_assertions)

    # 3. Bootstrap on fresh engine with existing populated ledger is blocked
    dag2 = BeliefDAG()
    engine2 = RevalidationEngine(dag2, ledger)
    with pytest.raises(RuntimeError, match="Ledger already contains active beliefs"):
        engine2.bootstrap(baseline_assertions[:5])

    # In-memory remains empty until load_from_ledger
    assert len(dag2.all_beliefs()) == 0
    engine2.load_from_ledger()
    assert len(dag2.all_beliefs()) == len(baseline_assertions)


def test_t33_temporal_semantics_valid_vs_system_time_decoupling(baseline_assertions):
    """Verify that valid-time and system-time are decoupled:
    1. bootstrap(valid_time=T_v0) sets valid_from=T_v0, system_from=T_s0 (monotonic now).
    2. revalidate(..., valid_time=T_v1) closes system_to=T_s1 and preserves original validity.
    3. Replaced belief's valid_to is NOT equated with system_to.
    4. Historical as_of queries in both temporal dimensions return exact expected versions.
    """
    t_v0 = "2026-10-01T00:00:00+00:00"
    t_v1 = "2026-10-10T12:00:00+00:00"

    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)

    # 1. Bootstrap at historical valid time T_v0
    engine.bootstrap(baseline_assertions, valid_time=t_v0)
    t_s0 = engine.last_system_time
    assert t_s0 > t_v0  # System time is current, valid time is historical

    boot_belief = dag.get_belief("component:sample2_warehouse_available")
    assert boot_belief.valid_from == t_v0
    assert boot_belief.system_from == t_s0

    # 2. Revalidate with explicit real-world change time T_v1
    mutated = [
        Assertion(
            subject_id=a.subject_id,
            label=".available(sku: str)" if a.evidence_id == "sample2_warehouse_available:exists" else a.label,
            source_file=a.source_file,
            kind=a.kind,
            predicate=a.predicate,
        )
        for a in baseline_assertions
    ]
    engine.revalidate("sample2.py", mutated, valid_time=t_v1)
    t_s1 = engine.last_system_time
    assert t_s1 > t_s0

    # 3. Check ledger history of replaced belief
    hist = ledger.history("component:sample2_warehouse_available")
    assert len(hist) == 2

    # Old version: the original open domain interval remains recorded.
    old_ver = hist[0]
    assert old_ver["valid_from"] == t_v0
    assert old_ver["valid_to"] is None
    assert old_ver["system_from"] == t_s0
    assert old_ver["system_to"] <= t_s1
    assert old_ver["valid_to"] != old_ver["system_to"]  # Decoupled!

    # New version: valid_from starts at T_v1, system_from starts at close_time
    new_ver = hist[1]
    assert new_ver["valid_from"] == t_v1
    assert new_ver["valid_to"] is None
    assert new_ver["system_from"] >= old_ver["system_to"]
    assert new_ver["system_to"] is None

    # 4. Point-in-time validity query: as known at t_s0, old version held at 2026-10-05
    as_of_v_mid = ledger.as_of_valid_time("2026-10-05T00:00:00+00:00", system_time=t_s0)
    b_mid = next(r for r in as_of_v_mid if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available()" in b_mid["description"]

    # Point-in-time validity query: after T_v1, new version holds
    as_of_v_after = ledger.as_of_valid_time("2026-10-12T00:00:00+00:00")
    b_after = next(r for r in as_of_v_after if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available(sku: str)" in b_after["description"]

    # Point-in-time system query: before T_s1, RI only knew old version
    as_of_s_past = ledger.as_of_system_time(t_s0)
    b_past = next(r for r in as_of_s_past if r["belief_id"] == "component:sample2_warehouse_available")
    assert ".available()" in b_past["description"]



"""tests/test_ri007_derivation.py — RI-007 Derived-Belief Engine Tests

Covers the deterministic derivation layer implemented in
ri/derivation.py, ri/derived_engine.py, ri/full_comparator.py and
ri/metrics.py, plus its FastAPI surface and ledger persistence.

Scenario shapes mirror the independent fixtures under
workspace/lane-b/research-prep/fixtures/derivation_scenarios.json
(S01-S10) using domain-independent synthetic assertions only.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import ri.derived_engine as de_mod
import ri.full_comparator as fc_mod
from ri.adapter import Assertion
from ri.app import create_app
from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.config import init_engine
from ri.derivation import (
    DerivedBelief, DerivationRegistry, RuleSpec, evaluate_rule,
)
from ri.derived_engine import DerivedBeliefEngine
from ri.full_comparator import run_full_comparator

JAN = "2026-01-01T00:00:00+00:00"
FEB = "2026-02-01T00:00:00+00:00"
MAR = "2026-03-01T00:00:00+00:00"


# ── Assertion helpers ─────────────────────────────────────────────────────────

def exists(subject: str, file: str = "svc.py", eid: str | None = None) -> Assertion:
    return Assertion(
        subject_id=subject, label=subject, source_file=file,
        kind="component", predicate="exists",
        evidence_id=eid or f"{subject}:exists",
    )


def dep(subject: str, predicate: str, obj: str, file: str = "svc.py",
        eid: str | None = None, obj_kind: str = "") -> Assertion:
    return Assertion(
        subject_id=subject, label=f"{subject} {predicate} {obj}",
        source_file=file, kind="dependency", predicate=predicate,
        object_id=obj, object_label=obj, object_kind=obj_kind,
        evidence_id=eid or f"{subject}:{predicate}:{obj}",
    )


def claim(subject: str, value: str, file: str = "cfg.py") -> Assertion:
    return Assertion(
        subject_id=subject, label=f"{subject} claims {value}",
        source_file=file, kind="concept", predicate="claims_state",
        object_id=value, object_label=value,
        evidence_id=f"{subject}:claims_state:{value}",
    )


def spec(bid: str, rule: str, params: dict | None = None,
         evidence: tuple[str, ...] = (), parents: tuple[str, ...] = ()) -> RuleSpec:
    return RuleSpec(
        belief_id=bid, rule_id=rule, params=params or {},
        evidence_ids=frozenset(evidence), parent_belief_ids=frozenset(parents),
    )


def make_stack(tmp_path: Path):
    engine, ledger, dag = init_engine(db_path=tmp_path / "ri007.db")
    registry = DerivationRegistry()
    derived = DerivedBeliefEngine(engine, registry)
    return engine, ledger, dag, registry, derived


def base_corpus() -> list[Assertion]:
    """mod_svc anchored component with two outbound deps + isolated component."""
    return [
        exists("mod_svc"),
        exists("dep_db", "db.py"),
        exists("dep_log", "log.py"),
        exists("isolated_cli", "cli.py"),
        dep("mod_svc", "calls", "dep_db"),
        dep("mod_svc", "uses", "dep_log"),
    ]


# ── 1. Pure rule evaluator semantics ─────────────────────────────────────────

def test_direct_exact_rule():
    a = exists("x")
    assertions = {a.evidence_id: a}
    s = spec("component:x", "DIRECT_EXACT", evidence=(a.evidence_id,))
    state, active, conflict, _ = evaluate_rule(s, assertions, {})
    assert (state, conflict) == ("SUPPORTED_VALID", False)
    assert active == frozenset({a.evidence_id})

    state, active, _, _ = evaluate_rule(s, {}, {})
    assert state == "UNSUPPORTED_WITHDRAWN" and not active


def test_r1_multi_evidence_coupling_threshold():
    assertions = {a.evidence_id: a for a in base_corpus()}
    s = spec(
        "derived:coupled:mod_svc", "R1_MULTI_EVIDENCE_COUPLING",
        params={"anchor_evidence_id": "mod_svc:exists", "subject_id": "mod_svc",
                "min_outbound": 2},
        evidence=("mod_svc:exists",),
    )
    state, active, conflict, _ = evaluate_rule(s, assertions, {})
    assert state == "SUPPORTED_VALID" and not conflict
    assert "mod_svc:calls:dep_db" in active and "mod_svc:uses:dep_log" in active

    # Drop below threshold -> withdrawn
    reduced = {k: v for k, v in assertions.items() if k != "mod_svc:uses:dep_log"}
    state, _, _, _ = evaluate_rule(s, reduced, {})
    assert state == "UNSUPPORTED_WITHDRAWN"


def test_r6_claim_consistency_conflict_and_grounding():
    conflict_assertions = {
        a.evidence_id: a
        for a in [claim("auth_cfg", "OAuth2_PKCE"), claim("auth_cfg", "SAML")]
    }
    s = spec("derived:consistency:auth_cfg", "R6_CONFLICT_AND_ISOLATION",
             params={"mode": "claim_consistency", "subject_id": "auth_cfg",
                     "predicate": "claims_state"})
    state, active, conflict, _ = evaluate_rule(s, conflict_assertions, {})
    assert state == "CONTRADICTED_CONFLICT" and conflict
    assert len(active) == 2

    stub = dep("mod_svc", "uses", "ExternalStubSym", "svc.py",
               obj_kind="external_symbol_stub")
    g = spec("derived:grounding:mod_stub", "R6_CONFLICT_AND_ISOLATION",
             params={"mode": "grounding_check", "subject_id": "mod_svc"},
             evidence=(stub.evidence_id,))
    assertions = {stub.evidence_id: stub}
    state, active, _, _ = evaluate_rule(g, assertions, {})
    assert state == "PROVISIONALLY_UNRESOLVED"
    assert active == frozenset({stub.evidence_id})


# ── 2. Bootstrap, auto-discovery, persistence ────────────────────────────────

def test_bootstrap_auto_discovers_r1_and_persists(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    engine.bootstrap(base_corpus(), valid_time=JAN)
    count = derived.bootstrap_derived()

    assert count == 1
    db = derived.derived_beliefs["derived:coupled:mod_svc"]
    assert db.research_state == "SUPPORTED_VALID"
    assert db.storage_status == "CURRENT"
    assert db.rule_id == "R1_MULTI_EVIDENCE_COUPLING"

    # Persisted as a first-class Belief in DAG + bitemporal ledger
    belief = dag.get_belief("derived:coupled:mod_svc")
    assert belief is not None and belief.status == "CURRENT"
    assert "mod_svc:calls:dep_db" in belief.evidence_ids
    hist = ledger.history("derived:coupled:mod_svc")
    assert len(hist) == 1 and hist[0]["status"] == "CURRENT"
    rows = ledger.load_derived_states()
    assert [r["belief_id"] for r in rows] == ["derived:coupled:mod_svc"]
    ledger.close()


def test_no_change_reconcile_is_empty_set(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    engine.bootstrap(base_corpus(), valid_time=JAN)
    derived.bootstrap_derived()

    report = derived.reconcile(base_corpus(), valid_time=FEB)
    m = report.metrics
    assert m.evals_existing_targeted == 0
    assert m.eligible_existing_count == 1
    assert m.empty_set_detection_accuracy == 1.0
    assert m.avoided_existing_pct == 100.0
    assert m.targeted_vs_full_parity is True
    assert m.stale_belief_rate == 0.0
    assert m.unaffected_belief_invariance == 1.0
    ledger.close()


# ── 3. Targeted transitions mirror fixture scenarios ─────────────────────────

def test_s03_conjunctive_removal_withdraws_only_gate(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    # Third outbound dep keeps derived:coupled:mod_svc satisfiable after the
    # conjunctive support removal (R1 needs >= 2 outbound assertions).
    assertions = base_corpus() + [dep("mod_svc", "imports", "dep_db")]
    engine.bootstrap(assertions, valid_time=JAN)
    registry.register(spec(
        "derived:conjunctive:g1", "R3_CONJUNCTIVE_GATE",
        evidence=("mod_svc:calls:dep_db", "mod_svc:uses:dep_log"),
        parents=("component:mod_svc",),
    ))
    derived.bootstrap_derived()
    assert derived.derived_beliefs["derived:conjunctive:g1"].research_state == "SUPPORTED_VALID"
    assert derived.derived_beliefs["derived:coupled:mod_svc"].research_state == "SUPPORTED_VALID"

    nxt = [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"]
    report = derived.reconcile(nxt, changed_file="svc.py", valid_time=FEB)

    g1 = report.derived_states["derived:conjunctive:g1"]
    assert g1.research_state == "UNSUPPORTED_WITHDRAWN"
    assert g1.storage_status == "INVALIDATED"
    assert g1.confidence == 0.0
    # Coupled belief re-evaluated (dynamic trigger) but remains supported
    coupled = report.derived_states["derived:coupled:mod_svc"]
    assert coupled.research_state == "SUPPORTED_VALID"
    assert report.metrics.targeted_vs_full_parity is True
    assert report.metrics.affected_set_recall == 1.0
    assert report.metrics.stale_belief_rate == 0.0
    assert dag.get_belief("derived:conjunctive:g1").status == "INVALIDATED"
    ledger.close()


def test_s04_alternative_support_survives_partial_removal(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = [
        exists("mod_svc"), exists("dep_db", "db.py"), exists("dep_log", "log.py"),
        dep("mod_svc", "uses", "dep_log"),
        dep("mod_svc", "uses", "dep_log", "helper.py", "mod_svc:uses:dep_log@helper.py"),
    ]
    engine.bootstrap(assertions, valid_time=JAN)
    registry.register(spec(
        "derived:alt_supported:dep_log", "R2_ALTERNATIVE_SUPPORT",
        evidence=("mod_svc:uses:dep_log", "mod_svc:uses:dep_log@helper.py"),
    ))
    derived.bootstrap_derived()

    nxt = [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log@helper.py"]
    report = derived.reconcile(nxt, changed_file="helper.py", valid_time=FEB)

    alt = report.derived_states["derived:alt_supported:dep_log"]
    assert alt.research_state == "SUPPORTED_VALID"
    assert alt.storage_status == "CURRENT"
    assert alt.active_supports == frozenset({"mod_svc:uses:dep_log"})
    ledger.close()


def test_s06_diamond_tip_evaluated_once_and_chain_propagates(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = base_corpus() + [
        exists("diamond_root", "root.py"),
        dep("mod_svc", "inherits", "diamond_root"),
    ]
    engine.bootstrap(assertions, valid_time=JAN)
    for s in [
        spec("derived:diamond_left:D", "R3_CONJUNCTIVE_GATE",
             evidence=("diamond_root:exists",), parents=("component:diamond_root",)),
        spec("derived:diamond_right:D", "R3_CONJUNCTIVE_GATE",
             parents=("component:diamond_root",)),
        spec("derived:diamond_tip:D", "R5_DIAMOND_CONVERGENCE",
             parents=("derived:diamond_left:D", "derived:diamond_right:D")),
        spec("derived:chain:mod_svc:D", "R4_TRANSITIVE_DERIVED_CHAIN",
             evidence=("mod_svc:inherits:diamond_root",),
             parents=("derived:coupled:mod_svc", "derived:diamond_tip:D")),
    ]:
        registry.register(s)
    derived.bootstrap_derived()
    assert derived.derived_beliefs["derived:diamond_tip:D"].research_state == "SUPPORTED_VALID"

    calls: dict[str, int] = {}
    orig = de_mod.evaluate_rule

    def _spy(rule_spec, assertions_map, resolved):
        calls[rule_spec.belief_id] = calls.get(rule_spec.belief_id, 0) + 1
        return orig(rule_spec, assertions_map, resolved)

    de_mod.evaluate_rule = _spy
    fc_mod.evaluate_rule = _spy
    try:
        nxt = [a for a in assertions if a.evidence_id != "diamond_root:exists"]
        report = derived.reconcile(nxt, changed_file="root.py", valid_time=FEB)
    finally:
        de_mod.evaluate_rule = orig
        fc_mod.evaluate_rule = orig

    states = report.derived_states
    assert states["derived:diamond_tip:D"].research_state == "UNSUPPORTED_WITHDRAWN"
    assert states["derived:chain:mod_svc:D"].research_state == "UNSUPPORTED_WITHDRAWN"
    # mod_svc coupling loses the inherits edge but keeps >= 2 outbound deps,
    # so it is re-evaluated (dynamic R1 trigger) yet remains SUPPORTED_VALID.
    assert states["derived:coupled:mod_svc"].research_state == "SUPPORTED_VALID"
    # Tip evaluated exactly once in targeted arm + once in full comparator
    assert calls["derived:diamond_tip:D"] == 2
    assert report.metrics.targeted_vs_full_parity is True
    assert report.metrics.affected_set_recall == 1.0
    assert report.metrics.stale_belief_rate == 0.0
    ledger.close()


def test_s07_withdraw_then_restore_returns_supported(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = base_corpus()
    engine.bootstrap(assertions, valid_time=JAN)
    registry.register(spec(
        "derived:conjunctive:g1", "R3_CONJUNCTIVE_GATE",
        evidence=("mod_svc:calls:dep_db", "mod_svc:uses:dep_log"),
        parents=("component:mod_svc",),
    ))
    derived.bootstrap_derived()

    derived.reconcile(
        [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"],
        valid_time=FEB,
    )
    assert derived.derived_beliefs["derived:conjunctive:g1"].research_state == "UNSUPPORTED_WITHDRAWN"

    report = derived.reconcile(assertions, valid_time=MAR)
    g1 = report.derived_states["derived:conjunctive:g1"]
    assert g1.research_state == "SUPPORTED_VALID"
    assert g1.storage_status == "CURRENT"
    assert g1.version == 3  # bootstrap + withdraw + restore
    ledger.close()


def test_s08_new_derivable_belief_discovered_as_n_new(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    # Only one outbound dep initially -> R1 not yet satisfiable
    assertions = [a for a in base_corpus() if a.evidence_id != "mod_svc:uses:dep_log"]
    engine.bootstrap(assertions, valid_time=JAN)
    derived.bootstrap_derived()
    assert "derived:coupled:mod_svc" not in derived.derived_beliefs

    report = derived.reconcile(base_corpus(), valid_time=FEB)
    assert "derived:coupled:mod_svc" in report.derived_newly_created_ids
    assert report.derived_states["derived:coupled:mod_svc"].research_state == "SUPPORTED_VALID"
    # N_new is disjoint from eligible existing set and never counted as avoided
    assert report.metrics.newly_derived_count == 1
    assert report.metrics.eligible_existing_count == 0
    ledger.close()


def test_s09_unrelated_change_preserves_derived_subgraph(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = base_corpus() + [
        exists("alpha_node", "alpha.py"),
        dep("alpha_node", "uses", "dep_db", "alpha.py"),
    ]
    engine.bootstrap(assertions, valid_time=JAN)
    derived.bootstrap_derived()
    assert "derived:coupled:mod_svc" in derived.derived_beliefs

    # Semantic change confined to alpha.py: relabel the alpha component
    nxt = [
        Assertion(subject_id="alpha_node", label="AlphaNodeV2", source_file="alpha.py",
                  kind="component", predicate="exists", evidence_id="alpha_node:exists")
        if a.evidence_id == "alpha_node:exists" else a
        for a in assertions
    ]
    report = derived.reconcile(nxt, changed_file="alpha.py", valid_time=FEB)

    coupled = report.derived_states["derived:coupled:mod_svc"]
    assert coupled.research_state == "SUPPORTED_VALID"
    assert coupled.version == 1  # untouched: zero version writes
    assert report.metrics.unaffected_belief_invariance == 1.0
    assert report.metrics.targeted_vs_full_parity is True
    ledger.close()


def test_s10_conflict_and_unresolved_states(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = [
        exists("mod_svc"), exists("auth_cfg", "cfg.py"),
        claim("auth_cfg", "OAuth2_PKCE"),
        dep("mod_svc", "uses", "ExternalStubSym", obj_kind="external_symbol_stub"),
    ]
    engine.bootstrap(assertions, valid_time=JAN)
    registry.register(spec(
        "derived:consistency:auth_cfg", "R6_CONFLICT_AND_ISOLATION",
        params={"mode": "claim_consistency", "subject_id": "auth_cfg",
                "predicate": "claims_state"},
    ))
    registry.register(spec(
        "derived:conjunctive:auth_depend", "R3_CONJUNCTIVE_GATE",
        parents=("derived:consistency:auth_cfg",),
    ))
    registry.register(spec(
        "derived:grounding:mod_stub", "R6_CONFLICT_AND_ISOLATION",
        params={"mode": "grounding_check", "subject_id": "mod_svc"},
        evidence=("mod_svc:uses:ExternalStubSym",),
    ))
    derived.bootstrap_derived()

    states = derived.derived_beliefs
    assert states["derived:consistency:auth_cfg"].research_state == "SUPPORTED_VALID"
    assert states["derived:grounding:mod_stub"].research_state == "PROVISIONALLY_UNRESOLVED"
    assert states["derived:grounding:mod_stub"].storage_status == "STALE"

    # Introduce contradictory second claim -> conflict propagates to parent gate
    nxt = assertions + [claim("auth_cfg", "SAML")]
    report = derived.reconcile(nxt, valid_time=FEB)
    states = report.derived_states
    assert states["derived:consistency:auth_cfg"].research_state == "CONTRADICTED_CONFLICT"
    assert states["derived:consistency:auth_cfg"].conflict_flag is True
    assert states["derived:conjunctive:auth_depend"].research_state == "CONTRADICTED_CONFLICT"
    assert states["derived:grounding:mod_stub"].research_state == "PROVISIONALLY_UNRESOLVED"
    assert report.metrics.targeted_vs_full_parity is True
    assert report.metrics.stale_belief_rate == 0.0
    ledger.close()


# ── 4. Full comparator independence ─────────────────────────────────────────

def test_full_comparator_evaluates_every_eligible_belief(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = {a.evidence_id: a for a in base_corpus()}
    engine.bootstrap(list(assertions.values()), valid_time=JAN)
    registry.register(spec(
        "derived:coupled:mod_svc", "R1_MULTI_EVIDENCE_COUPLING",
        params={"anchor_evidence_id": "mod_svc:exists", "subject_id": "mod_svc",
                "min_outbound": 2},
        evidence=("mod_svc:exists",),
    ))
    derived.bootstrap_derived()
    # Manually seed two extra derived states to widen B_t
    extra = DerivedBelief.make(
        "derived:alt:x", "R2_ALTERNATIVE_SUPPORT", {}, frozenset({"mod_svc:uses:dep_log"}),
        frozenset(), "SUPPORTED_VALID", frozenset({"mod_svc:uses:dep_log"}), "ok",
    )
    prev = dict(derived.derived_beliefs)
    prev["derived:alt:x"] = extra
    registry.register(spec("derived:alt:x", "R2_ALTERNATIVE_SUPPORT",
                           evidence=("mod_svc:uses:dep_log",)))

    calls = {"n": 0}
    orig = de_mod.evaluate_rule
    orig_fc = fc_mod.evaluate_rule

    def _spy(rule_spec, amap, resolved):
        calls["n"] += 1
        return orig(rule_spec, amap, resolved)

    de_mod.evaluate_rule = _spy
    fc_mod.evaluate_rule = _spy
    try:
        full_states, ref_affected, evals_full = run_full_comparator(
            previous_derived=prev, assertions=assertions, registry=registry,
        )
    finally:
        de_mod.evaluate_rule = orig
        fc_mod.evaluate_rule = orig_fc

    assert evals_full == len(prev) == 2
    assert calls["n"] == 2  # zero selector pruning: every belief evaluated
    assert "derived:alt:x" in full_states
    ledger.close()


# ── 5. Persistence and restart ───────────────────────────────────────────────

def test_derived_state_survives_restart(tmp_path):
    db_file = tmp_path / "restart.db"
    engine, ledger, dag = init_engine(db_path=db_file)
    registry = DerivationRegistry()
    derived = DerivedBeliefEngine(engine, registry)
    assertions = base_corpus()
    engine.bootstrap(assertions, valid_time=JAN)
    registry.register(spec(
        "derived:conjunctive:g1", "R3_CONJUNCTIVE_GATE",
        evidence=("mod_svc:calls:dep_db", "mod_svc:uses:dep_log"),
        parents=("component:mod_svc",),
    ))
    derived.bootstrap_derived()
    derived.reconcile(
        [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"],
        valid_time=FEB,
    )
    before = {k: v for k, v in derived.derived_beliefs.items()}
    ledger.close()

    # --- restart ---
    engine2, ledger2, dag2 = init_engine(db_path=db_file)
    registry2 = DerivationRegistry()
    derived2 = DerivedBeliefEngine(engine2, registry2)
    restored = derived2.restore_from_ledger()

    assert restored == len(before)
    for bid, old in before.items():
        new = derived2.derived_beliefs[bid]
        assert new.research_state == old.research_state
        assert new.storage_status == old.storage_status
        assert new.version == old.version
        assert new.active_supports == old.active_supports
        assert new.conflict_flag == old.conflict_flag
    assert dag2.get_belief("derived:conjunctive:g1").status == "INVALIDATED"
    # Derived layer keeps working after restart
    report = derived2.reconcile(assertions, valid_time=MAR)
    assert report.derived_states["derived:conjunctive:g1"].research_state == "SUPPORTED_VALID"
    ledger2.close()


# ── 6. FastAPI surface ───────────────────────────────────────────────────────

def _api_assertion_dict(a: Assertion) -> dict:
    return {
        "evidence_id": a.evidence_id,
        "subject_id": a.subject_id,
        "label": a.label,
        "source_file": a.source_file,
        "kind": a.kind,
        "predicate": a.predicate,
        "object_id": a.object_id,
        "object_label": a.object_label,
        "object_kind": a.object_kind,
        "confidence_tier": a.confidence_tier,
    }


def test_api_derived_endpoints(tmp_path):
    app = create_app(db_path=tmp_path / "api.db")
    with TestClient(app) as client:
        engine = app.state.engine
        engine.bootstrap(base_corpus(), valid_time=JAN)

        r = client.post("/api/derived/register", json={
            "belief_id": "derived:conjunctive:g1",
            "rule_id": "R3_CONJUNCTIVE_GATE",
            "evidence_ids": ["mod_svc:calls:dep_db", "mod_svc:uses:dep_log"],
            "parent_belief_ids": ["component:mod_svc"],
        })
        assert r.status_code == 200
        assert r.json()["derived_belief_count"] >= 1  # register triggers evaluation

        beliefs = client.get("/api/derived").json()
        ids = {b["belief_id"] for b in beliefs}
        assert "derived:coupled:mod_svc" in ids
        assert "derived:conjunctive:g1" in ids

        one = client.get("/api/derived/derived:conjunctive:g1").json()
        assert one["research_state"] == "SUPPORTED_VALID"
        assert one["rule_id"] == "R3_CONJUNCTIVE_GATE"

        # Derived reconcile with explicit new assertions
        nxt = [a for a in base_corpus() if a.evidence_id != "mod_svc:uses:dep_log"]
        r = client.post("/api/derived/reconcile", json={
            "new_assertions": [_api_assertion_dict(a) for a in nxt],
            "valid_time": FEB,
        })
        assert r.status_code == 200
        body = r.json()
        assert "derived:conjunctive:g1" in body["derived"]["affected_ids"]
        assert body["metrics"]["targeted_vs_full_parity"] is True
        g1 = client.get("/api/derived/derived:conjunctive:g1").json()
        assert g1["research_state"] == "UNSUPPORTED_WITHDRAWN"

        metrics = client.get("/api/derived-metrics").json()
        assert metrics["eligible_existing_count"] >= 1
        assert metrics["evals_existing_full"] >= metrics["evals_existing_targeted"]

        # /api/reconcile also propagates into the derived layer
        r = client.post("/api/reconcile", json={
            "new_assertions": [_api_assertion_dict(a) for a in base_corpus()],
            "valid_time": MAR,
        })
        assert r.status_code == 200
        assert r.json()["derived"]["metrics"]["targeted_vs_full_parity"] is True
        restored = client.get("/api/derived/derived:conjunctive:g1").json()
        assert restored["research_state"] == "SUPPORTED_VALID"


@pytest.mark.parametrize("initialized", [False, True], ids=["fresh", "initialized"])
def test_api_rejects_unknown_rule_without_mutation(tmp_path, initialized):
    database = tmp_path / "unknown_rule.db"
    app = create_app(db_path=database, codebase_path=tmp_path)
    registration = {
        "belief_id": "derived:alt:dep_db",
        "rule_id": "R2_ALTERNATIVE_SUPPORT",
        "evidence_ids": ["dep_db:exists"],
    }
    with TestClient(app, raise_server_exceptions=False) as client:
        if initialized:
            app.state.engine.bootstrap(base_corpus(), valid_time=JAN)
            registered = client.post("/api/derived/register", json=registration)
            assert registered.status_code == 200
            assert registered.json()["registered"] == registration["belief_id"]

        before_specs = app.state.registry.all_specs()
        before_database = database.read_bytes()
        before_status = client.get("/api/status").json()
        before_derived = client.get("/api/derived").json()
        rejected = client.post("/api/derived/register", json={**registration, "rule_id": "R_UNKNOWN"})

        unchanged = {
            "registry": app.state.registry.all_specs() == before_specs,
            "ledger": database.read_bytes() == before_database,
            "status": client.get("/api/status").json() == before_status,
            "derived": client.get("/api/derived").json() == before_derived,
        }
        assert (rejected.status_code, unchanged) == (422, dict.fromkeys(unchanged, True))
        assert rejected.json() == {"detail": [
            {"loc": ["body", "rule_id"], "msg": "Unknown rule_id", "type": "value_error"},
        ]}


def test_api_derived_registration_preserves_internal_errors(tmp_path, monkeypatch):
    app = create_app(db_path=tmp_path / "fault.db", codebase_path=tmp_path)

    def fail(_spec):
        raise ValueError("unexpected registry failure")

    monkeypatch.setattr(app.state.registry, "register", fail)
    with TestClient(app) as client, pytest.raises(ValueError, match="unexpected registry failure"):
        client.post("/api/derived/register", json={"belief_id": "derived:valid", "rule_id": "R2_ALTERNATIVE_SUPPORT"})


def test_api_accepts_direct_exact_registration(tmp_path):
    app = create_app(db_path=tmp_path / "direct.db", codebase_path=tmp_path)
    with TestClient(app) as client:
        app.state.engine.bootstrap(base_corpus(), valid_time=JAN)
        registered = client.post("/api/derived/register", json={
            "belief_id": "derived:exact:dep_db", "rule_id": "DIRECT_EXACT", "evidence_ids": ["dep_db:exists"],
        })
        assert registered.status_code == 200
        detail = client.get("/api/derived/derived:exact:dep_db")
        assert detail.status_code == 200
        assert detail.json()["research_state"] == "SUPPORTED_VALID"
        assert detail.json()["active_supports"] == ["dep_db:exists"]


def test_api_derived_persistence_across_app_restart(tmp_path):
    db_file = tmp_path / "api_restart.db"
    app1 = create_app(db_path=db_file)
    with TestClient(app1) as client:
        app1.state.engine.bootstrap(base_corpus(), valid_time=JAN)
        client.post("/api/derived/register", json={
            "belief_id": "derived:coupled:mod_svc",
            "rule_id": "R1_MULTI_EVIDENCE_COUPLING",
            "params": {"anchor_evidence_id": "mod_svc:exists",
                       "subject_id": "mod_svc", "min_outbound": 2},
            "evidence_ids": ["mod_svc:exists"],
        })
        ids = {b["belief_id"] for b in client.get("/api/derived").json()}
        assert "derived:coupled:mod_svc" in ids

    app2 = create_app(db_path=db_file)
    with TestClient(app2) as client:
        beliefs = client.get("/api/derived").json()
        assert any(b["belief_id"] == "derived:coupled:mod_svc" for b in beliefs)
        one = client.get("/api/derived/derived:coupled:mod_svc").json()
        assert one["research_state"] == "SUPPORTED_VALID"
        assert one["version"] == 1


# ── 7. Durable pending-revalidation consistency ─────────────────────────────

def _rich_corpus() -> list[Assertion]:
    """base_corpus plus a third outbound dep so coupled survives one removal."""
    return base_corpus() + [dep("mod_svc", "imports", "dep_db")]


def _register_g1_and_alt(registry: DerivationRegistry) -> None:
    registry.register(spec(
        "derived:conjunctive:g1", "R3_CONJUNCTIVE_GATE",
        evidence=("mod_svc:calls:dep_db", "mod_svc:uses:dep_log"),
        parents=("component:mod_svc",),
    ))
    registry.register(spec(
        "derived:alt:dep_db", "R2_ALTERNATIVE_SUPPORT",
        evidence=("dep_db:exists",),
    ))


def test_pending_marker_cleared_on_successful_reconcile(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    engine.bootstrap(base_corpus(), valid_time=JAN)
    derived.bootstrap_derived()
    assert not ledger.is_derived_pending()

    derived.reconcile(base_corpus(), valid_time=FEB)
    assert not ledger.is_derived_pending()
    assert derived.is_pending is False
    ledger.close()


def test_failure_between_base_and_derived_leaves_durable_marker(tmp_path):
    engine, ledger, dag, registry, derived = make_stack(tmp_path)
    assertions = _rich_corpus()
    engine.bootstrap(assertions, valid_time=JAN)
    _register_g1_and_alt(registry)
    derived.bootstrap_derived()
    assert not ledger.is_derived_pending()
    hist_alt = len(ledger.history("derived:alt:dep_db"))

    # Crash simulation: base commit succeeds (marker committed with it),
    # then the derived persist stage raises.
    orig = derived._persist_derived

    def boom(*a, **k):
        raise RuntimeError("simulated derived-stage crash")

    derived._persist_derived = boom
    nxt = [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"]
    with pytest.raises(RuntimeError, match="simulated"):
        derived.reconcile(nxt, changed_file="svc.py", valid_time=FEB)
    derived._persist_derived = orig

    # Base transition committed; durable marker + error flag present; the
    # in-memory derived state is still the pre-transition (stale) one.
    assert ledger.is_derived_pending()
    assert derived.is_pending is True
    assert derived.last_error is not None
    assert derived.derived_beliefs["derived:conjunctive:g1"].research_state == "SUPPORTED_VALID"

    # In-process recovery applies the delta and clears the marker.
    changed = derived.recover_pending()
    assert changed >= 1
    assert not ledger.is_derived_pending()
    assert derived.last_error is None
    assert derived.derived_beliefs["derived:conjunctive:g1"].research_state == "UNSUPPORTED_WITHDRAWN"
    assert dag.get_belief("derived:conjunctive:g1").status == "INVALIDATED"
    # Unaffected derived belief gained no duplicate history rows.
    assert len(ledger.history("derived:alt:dep_db")) == hist_alt
    ledger.close()


def test_restart_recovers_pending_without_duplicating_history(tmp_path):
    db_file = tmp_path / "pending_restart.db"
    engine, ledger, dag = init_engine(db_path=db_file)
    registry = DerivationRegistry()
    derived = DerivedBeliefEngine(engine, registry)
    assertions = _rich_corpus()
    engine.bootstrap(assertions, valid_time=JAN)
    _register_g1_and_alt(registry)
    derived.bootstrap_derived()
    assert not ledger.is_derived_pending()
    hist = {
        bid: len(ledger.history(bid))
        for bid in ("derived:conjunctive:g1", "derived:alt:dep_db",
                    "derived:coupled:mod_svc")
    }

    # Commit a base transition, then die before the derived stage.
    orig = derived._persist_derived
    derived._persist_derived = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("simulated crash"))
    nxt = [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"]
    with pytest.raises(RuntimeError):
        derived.reconcile(nxt, changed_file="svc.py", valid_time=FEB)
    ledger.close()  # process exit with the marker still committed

    # --- restart: restore detects the marker and recovers automatically ---
    engine2, ledger2, dag2 = init_engine(db_path=db_file)
    registry2 = DerivationRegistry()
    # History snapshot at the post-crash point: the base commit already
    # recorded its own STALE transitions for evidence-affected composites;
    # recovery must add exactly one derived version for changed beliefs and
    # zero for unaffected ones (no duplicated belief history).
    pre_recovery = {
        bid: len(ledger2.history(bid))
        for bid in ("derived:conjunctive:g1", "derived:alt:dep_db",
                    "derived:coupled:mod_svc")
    }
    derived2 = DerivedBeliefEngine(engine2, registry2)
    restored = derived2.restore_from_ledger()

    assert restored == 3
    assert not ledger2.is_derived_pending()
    assert derived2.last_error is None
    states = derived2.derived_beliefs
    assert states["derived:conjunctive:g1"].research_state == "UNSUPPORTED_WITHDRAWN"
    assert states["derived:coupled:mod_svc"].research_state == "SUPPORTED_VALID"
    assert states["derived:alt:dep_db"].research_state == "SUPPORTED_VALID"
    assert dag2.get_belief("derived:conjunctive:g1").status == "INVALIDATED"

    assert len(ledger2.history("derived:conjunctive:g1")) == pre_recovery["derived:conjunctive:g1"] + 1
    assert len(ledger2.history("derived:coupled:mod_svc")) == pre_recovery["derived:coupled:mod_svc"] + 1
    assert len(ledger2.history("derived:alt:dep_db")) == pre_recovery["derived:alt:dep_db"]
    ledger2.close()


def test_no_misleading_current_status_while_pending(tmp_path):
    app = create_app(db_path=tmp_path / "pending_api.db")
    with TestClient(app) as client:
        engine = app.state.engine
        de = app.state.derived_engine
        assertions = base_corpus()
        engine.bootstrap(assertions, valid_time=JAN)
        de.bootstrap_derived()
        assert client.get("/api/status").json()["derived_pending"] is False

        # Base-only commit (as if the process died before the derived stage).
        nxt = [a for a in assertions if a.evidence_id != "mod_svc:uses:dep_log"]
        engine.reconcile_evidence(nxt, changed_file="svc.py", valid_time=FEB)

        st = client.get("/api/status").json()
        assert st["derived_pending"] is True
        # Derived views are explicitly flagged so CURRENT is not misleading.
        for item in client.get("/api/derived").json():
            assert item["pending_revalidation"] is True
        one = client.get("/api/derived/derived:coupled:mod_svc").json()
        assert one["pending_revalidation"] is True

        # A successful derived evaluation clears the flag.
        r = client.post("/api/derived/reconcile", json={
            "new_assertions": [_api_assertion_dict(a) for a in assertions],
            "valid_time": MAR,
        })
        assert r.status_code == 200
        assert client.get("/api/status").json()["derived_pending"] is False
        for item in client.get("/api/derived").json():
            assert item["pending_revalidation"] is False

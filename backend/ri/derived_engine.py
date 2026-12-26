"""ri/derived_engine.py — Derived-Belief Evaluation Engine

Orchestrates the derivation layer on top of the existing RevalidationEngine.
Keeps Graphify extraction strictly separate from belief evaluation.

Responsibilities:
1. After each base reconciliation, identify which derived beliefs are
   affected by the assertion diff (targeted path).
2. Evaluate affected derived beliefs in topological order using evaluate_rule().
3. Persist updated derived beliefs into the shared BeliefDAG, BitemporalLedger,
   and the derived_beliefs state table inside one transaction.
4. Discover newly satisfiable derived beliefs (N_new) from the registry.
5. Run the full comparator to establish A*_t and compute EvalMetrics.
6. Record all metrics without fabrication.

The existing RevalidationEngine and its tests are not modified.
"""
from __future__ import annotations

import time
from collections import ChainMap
from dataclasses import dataclass
from functools import wraps
from graphlib import TopologicalSorter, CycleError
from typing import Mapping, Optional

from ri.adapter import Assertion, diff_assertions
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger, LedgerBinding, validity_interval
from ri.derivation import (
    DerivedBelief, DerivationRegistry, RuleSpec, evaluate_rule,
)
from ri.full_comparator import run_full_comparator
from ri.metrics import EvalMetrics, Timer, compute_metrics
from ri.revalidate import RevalidationEngine, RevalidationReport


@dataclass
class DerivedRevalidationReport:
    """Extended report including derived-belief evaluation results."""
    base_report: RevalidationReport
    derived_affected_ids: frozenset[str]
    derived_newly_created_ids: frozenset[str]
    derived_avoided_ids: frozenset[str]
    metrics: EvalMetrics
    derived_states: dict[str, DerivedBelief]
    comparator_states: dict[str, DerivedBelief]
    newly_invalidated_count: int = 0

    @property
    def total_derived(self) -> int:
        return len(self.derived_states)

    def to_dict(self) -> dict:
        return {
            "base": {
                "changed_file": self.base_report.changed_file,
                "total_beliefs": self.base_report.total_beliefs,
                "revalidated_count": self.base_report.revalidated_count,
                "invalidated_count": self.base_report.invalidated_count,
                "added_count": self.base_report.added_count,
                "avoided_count": self.base_report.avoided_count,
            },
            "derived": {
                "affected_count": len(self.derived_affected_ids),
                "newly_created_count": len(self.derived_newly_created_ids),
                "avoided_count": len(self.derived_avoided_ids),
                "total_derived": self.total_derived,
                "newly_invalidated_count": self.newly_invalidated_count,
                "affected_ids": sorted(self.derived_affected_ids),
                "newly_created_ids": sorted(self.derived_newly_created_ids),
            },
            "metrics": self.metrics.to_dict(),
        }


def _topo_order_derived(beliefs: Mapping[str, DerivedBelief]) -> list[str]:
    try:
        return list(TopologicalSorter({
            bid: sorted(b.parent_belief_ids & beliefs.keys())
            for bid, b in sorted(beliefs.items())
        }).static_order())
    except CycleError as exc:
        raise ValueError(f"Cycle in derived belief graph: {exc.args[1]}") from exc


_BASE_STATUS_TO_RESEARCH = {
    "CURRENT": "SUPPORTED_VALID",
    "STALE": "NEEDS_REVIEW_PARTIAL",
    "INVALIDATED": "UNSUPPORTED_WITHDRAWN",
}


def _to_belief(
    db: DerivedBelief, valid_from: str, valid_to: Optional[str], system_from: str
) -> Belief:
    """Convert a DerivedBelief to a Belief for DAG/ledger persistence."""
    return Belief(
        belief_id=db.belief_id,
        description=db.explanation,
        confidence=db.confidence,
        evidence_ids=db.evidence_ids | db.active_supports,
        parent_belief_ids=db.parent_belief_ids,
        valid_from=valid_from,
        valid_to=valid_to,
        system_from=system_from,
        system_to=None,
        status=db.storage_status,
    )


def _derived_record(db: DerivedBelief, updated_at: str) -> dict:
    return {
        "belief_id": db.belief_id,
        "rule_id": db.rule_id,
        "params": dict(db.params),
        "evidence_ids": db.evidence_ids,
        "parent_belief_ids": db.parent_belief_ids,
        "research_state": db.research_state,
        "storage_status": db.storage_status,
        "confidence": db.confidence,
        "explanation": db.explanation,
        "conflict_flag": db.conflict_flag,
        "active_supports": db.active_supports,
        "version": db.version,
        "updated_at": updated_at,
    }


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._engine._ledger.state_operation():
            try:
                return method(self, *args, **kwargs)
            except Exception as exc:
                if self.is_pending:
                    self._last_error = f"{type(exc).__name__}: {exc}"
                raise
    return call


class DerivedBeliefEngine:
    """Wraps RevalidationEngine and adds deterministic derived-belief evaluation.

    Usage:
        engine = DerivedBeliefEngine(base_engine, registry)
        engine.bootstrap_derived()          # after base bootstrap / restore
        report = engine.reconcile(new_assertions, changed_file="adapter.py")
        # or, when the base engine already reconciled (e.g. live pipeline):
        report = engine.evaluate_derived(base_report, valid_from=..., valid_to=...)
    """

    def __init__(
        self,
        base_engine: RevalidationEngine,
        registry: DerivationRegistry,
    ) -> None:
        self._engine = base_engine
        self._registry = registry
        self._derived: dict[str, DerivedBelief] = {}  # current derived state
        self._prev_assertions: dict[str, Assertion] = {}
        self._last_metrics: Optional[EvalMetrics] = None
        self._last_error: Optional[str] = None
        # Every base-evidence commit durably marks derived revalidation as
        # pending inside the same ledger transaction; a successful derived
        # persist clears it. A crash between the two stages therefore leaves
        # a durable marker that restore_from_ledger() recovers from.
        self._engine.commit_hooks.append(self._mark_pending)

    @property
    def derived_beliefs(self) -> dict[str, DerivedBelief]:
        return dict(self._derived)

    def has_derived_belief(self, belief_id: str) -> bool:
        return belief_id in self._derived

    @property
    def is_pending(self) -> bool:
        """True while committed evidence awaits derived revalidation."""
        return self._engine._ledger.is_derived_pending()

    def _mark_pending(self, now: str, valid_from: str, valid_to: Optional[str]) -> None:
        """Commit hook: runs inside the base commit transaction."""
        self._engine._ledger.mark_derived_pending(now, valid_from, valid_to)

    @property
    def last_metrics(self) -> Optional[EvalMetrics]:
        return self._last_metrics

    @property
    def last_error(self) -> Optional[str]:
        """Error from the most recent derived-stage evaluation, if any.

        The base evidence reconciliation commits before the derived layer
        runs, so a derived-stage failure leaves persisted derived beliefs
        stale relative to the committed assertions. This flag makes that
        condition visible instead of silent; the next successful
        evaluate_derived()/bootstrap_derived() clears it.
        """
        return self._last_error

    # ── Persistence / restore ────────────────────────────────────────────────

    def restore_from_ledger(self) -> int:
        """Rebuild registry specs and derived state from persisted records.

        Called on application start after the base engine has loaded its
        ledger. Returns the number of derived beliefs restored. Records whose
        belief is no longer present in the DAG are skipped.
        """
        ledger: BitemporalLedger = self._engine._ledger
        dag: BeliefDAG = self._engine._dag
        restored: dict[str, DerivedBelief] = {}
        for rec in ledger.load_derived_states():
            bid = rec["belief_id"]
            self._registry.register(RuleSpec(
                belief_id=bid,
                rule_id=rec["rule_id"],
                params=dict(rec["params"]),
                evidence_ids=rec["evidence_ids"],
                parent_belief_ids=rec["parent_belief_ids"],
            ))
            if dag.get_belief(bid) is None:
                continue
            restored[bid] = DerivedBelief(
                belief_id=bid,
                rule_id=rec["rule_id"],
                params=dict(rec["params"]),
                evidence_ids=rec["evidence_ids"],
                parent_belief_ids=rec["parent_belief_ids"],
                research_state=rec["research_state"],
                storage_status=rec["storage_status"],
                confidence=rec["confidence"],
                explanation=rec["explanation"],
                conflict_flag=rec["conflict_flag"],
                active_supports=rec["active_supports"],
                version=rec["version"],
            )
        self._derived = restored
        if not self._engine.degraded:
            self._prev_assertions = self._engine.current_assertions
        # Durable pending marker => the last committed base transition never
        # completed derived revalidation (crash or derived-stage failure).
        # Re-evaluate all derived beliefs against the committed assertions
        # and persist only the delta; the marker clears inside that
        # transaction, so a failed recovery simply retries on next start.
        if ledger.is_derived_pending() and not self._engine.degraded:
            try:
                self.recover_pending()
            except Exception as exc:  # keep pending; surfaced via last_error
                self._last_error = f"{type(exc).__name__}: {exc}"
        return len(restored)

    def _base_resolved_view(
        self, assertions: Mapping[str, Assertion]
    ) -> dict[str, DerivedBelief]:
        """Synthetic DIRECT_EXACT states for base (non-derived) beliefs that
        registered rules reference as parent_belief_ids.

        Rule parents may point at ordinary evidence-backed beliefs (e.g.
        ``component:mod_svc``). Those live in the BeliefDAG, not in the derived
        map, so they are exposed to evaluate_rule() as resolved states mapped
        from their storage status. Derived beliefs always take precedence via
        ChainMap ordering at call sites.
        """
        dag: BeliefDAG = self._engine._dag
        needed = {
            pid
            for s in self._registry.all_specs()
            for pid in s.parent_belief_ids
        } - set(self._derived)
        view: dict[str, DerivedBelief] = {}
        for pid in needed:
            b = dag.get_belief(pid)
            if b is None:
                continue
            rstate = _BASE_STATUS_TO_RESEARCH.get(b.status, "UNSUPPORTED_WITHDRAWN")
            view[pid] = DerivedBelief.make(
                pid, "DIRECT_EXACT", {}, b.evidence_ids, frozenset(),
                rstate, frozenset(e for e in b.evidence_ids if e in assertions),
                f"Base belief '{pid}' status {b.status}.",
            )
        return view

    def _persist_derived(
        self,
        beliefs: list[Belief],
        derived: list[DerivedBelief],
        now: str,
    ) -> None:
        """Atomically persist belief rows and derived-state rows, then adopt DAG."""
        dag: BeliefDAG = self._engine._dag
        ledger: BitemporalLedger = self._engine._ledger
        dag.validate_updates(beliefs)
        staged = dag.stage_updates(beliefs) if beliefs else None
        with ledger.transaction():
            for b in beliefs:
                ledger.upsert(b, system_time=now)
            for db in derived:
                ledger.save_derived_state(_derived_record(db, now))
            # Clearing the pending marker commits atomically with the
            # derived-state rows it qualifies.
            ledger.clear_derived_pending()
        if staged is not None:
            dag._adopt(staged)

    # ── Bootstrap ────────────────────────────────────────────────────────────

    def _evaluate_all(
        self, assertions: Mapping[str, Assertion]
    ) -> dict[str, DerivedBelief]:
        """Evaluate every registered/auto-discovered rule against assertions.

        Deterministic full pass in topological order; used by bootstrap and
        by pending-recovery so both produce identical states.
        """
        self._registry.auto_discover_r1(assertions, self._derived)
        all_specs = {s.belief_id: s for s in self._registry.all_specs()}
        base_view = self._base_resolved_view(assertions)
        resolved: dict[str, DerivedBelief] = {}
        resolved_view = ChainMap(resolved, base_view)
        for bid in _topo_order_derived({
            bid: DerivedBelief.make(
                bid, s.rule_id, s.params, s.evidence_ids, s.parent_belief_ids,
                "SUPPORTED_VALID", frozenset(), "", version=1,
            )
            for bid, s in all_specs.items()
        }):
            spec = all_specs[bid]
            rstate, active, conflict, expl = evaluate_rule(spec, assertions, resolved_view)
            resolved[bid] = DerivedBelief.make(
                bid, spec.rule_id, spec.params, spec.evidence_ids,
                spec.parent_belief_ids, rstate, active, expl, conflict,
            )
        return resolved

    @staticmethod
    def _merge_versions(
        old: Mapping[str, DerivedBelief],
        new: Mapping[str, DerivedBelief],
    ) -> dict[str, DerivedBelief]:
        """Preserve persisted versions: unchanged beliefs keep their version,
        changed beliefs bump exactly once."""
        merged: dict[str, DerivedBelief] = {}
        for bid, db in new.items():
            prev = old.get(bid)
            if prev is None:
                merged[bid] = db
            else:
                merged[bid] = prev.with_version_bump(
                    db.research_state, db.active_supports,
                    db.explanation, db.conflict_flag,
                )
        return merged

    @staticmethod
    def _delta(
        old: Mapping[str, DerivedBelief],
        new: Mapping[str, DerivedBelief],
    ) -> dict[str, DerivedBelief]:
        """Beliefs that are new or whose state changed vs the previous map."""
        return {
            bid: db for bid, db in new.items()
            if bid not in old
            or db.research_state != old[bid].research_state
            or db.active_supports != old[bid].active_supports
            or db.conflict_flag != old[bid].conflict_flag
        }

    @_serialized
    def bootstrap_derived(self, valid_from: str = "") -> int:
        """Evaluate all registered rules against the current assertion snapshot.
        Called once after the base engine is bootstrapped or restored.
        Returns the number of derived beliefs created.
        """
        assertions = self._engine.current_assertions
        vf, vt = self._engine._ledger.derived_pending_interval() if self.is_pending else validity_interval(valid_from or None, None)
        now = self._engine._next_system_time()

        resolved = self._merge_versions(self._derived, self._evaluate_all(assertions))
        changed = self._delta(self._derived, resolved)

        # Persist only the delta so re-bootstraps never duplicate belief
        # history for unchanged derived beliefs.
        if changed or self.is_pending:
            beliefs = [_to_belief(db, vf, vt, now) for db in changed.values()]
            self._persist_derived(beliefs, list(changed.values()), now)
        self._derived = resolved
        self._prev_assertions = dict(assertions)
        self._last_error = None
        return len(resolved)

    @_serialized
    def recover_pending(self) -> int:
        """Repair an incomplete derived revalidation after a crash/failure.

        Re-evaluates all derived beliefs against the committed assertions,
        persists only the delta, and clears the durable pending marker inside
        the same transaction. Returns the number of changed derived beliefs.
        """
        ledger: BitemporalLedger = self._engine._ledger
        if not ledger.is_derived_pending():
            return 0
        if self._engine.degraded or self._engine.last_system_time is None:
            raise RuntimeError(
                "Cannot recover derived state: base engine is not ready"
            )
        assertions = self._engine.current_assertions
        now = self._engine._next_system_time()
        resolved = self._merge_versions(self._derived, self._evaluate_all(assertions))
        changed = self._delta(self._derived, resolved)
        vf, vt = ledger.derived_pending_interval()
        beliefs = [_to_belief(db, vf, vt, now) for db in changed.values()]
        self._persist_derived(beliefs, list(changed.values()), now)
        self._derived = resolved
        self._prev_assertions = dict(assertions)
        self._last_error = None
        return len(changed)

    # ── Reconciliation ───────────────────────────────────────────────────────

    @_serialized
    def reconcile(
        self,
        new_assertions: list[Assertion],
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
        *,
        valid_to: Optional[str] = None,
        run_comparator: bool = True,
        expected_binding: LedgerBinding | None = None,
    ) -> DerivedRevalidationReport:
        """Run base reconciliation then evaluate affected derived beliefs."""
        if self.is_pending:
            self.recover_pending()
        prev_assertions = (
            self._prev_assertions
            if self._prev_assertions
            else self._engine.current_assertions
        )
        base_report = self._engine.reconcile_evidence(
            new_assertions, changed_file=changed_file,
            valid_time=valid_time, valid_to=valid_to, expected_binding=expected_binding,
        )
        vf, vt = validity_interval(valid_time, valid_to)
        return self.evaluate_derived(
            base_report,
            valid_from=vf,
            valid_to=vt,
            prev_assertions=prev_assertions,
            run_comparator=run_comparator,
        )

    @_serialized
    def evaluate_derived(
        self,
        base_report: RevalidationReport,
        *,
        valid_from: str = "",
        valid_to: Optional[str] = None,
        prev_assertions: Optional[Mapping[str, Assertion]] = None,
        run_comparator: bool = True,
    ) -> DerivedRevalidationReport:
        """Evaluate the derived layer on top of an already-committed base report.

        Used both by reconcile() and by callers (e.g. the live pipeline or the
        /api/reconcile endpoint) that already ran RevalidationEngine themselves.
        """
        try:
            report = self._evaluate_derived_impl(
                base_report,
                valid_from=valid_from,
                valid_to=valid_to,
                prev_assertions=prev_assertions,
                run_comparator=run_comparator,
            )
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise
        self._last_error = None
        return report

    def _evaluate_derived_impl(
        self,
        base_report: RevalidationReport,
        *,
        valid_from: str = "",
        valid_to: Optional[str] = None,
        prev_assertions: Optional[Mapping[str, Assertion]] = None,
        run_comparator: bool = True,
    ) -> DerivedRevalidationReport:
        t_total_start = time.perf_counter()
        assertions = self._engine.current_assertions
        prev = dict(prev_assertions) if prev_assertions is not None else dict(self._prev_assertions)
        now = self._engine._next_system_time()
        base_view = self._base_resolved_view(assertions)

        # ── 1. Impact selection (targeted) ───────────────────────────────────
        with Timer() as t_impact:
            self._registry.auto_discover_r1(assertions, self._derived)

            # Semantic triggers: evidence IDs added, removed, or semantically
            # changed between the pre- and post-transition snapshots. Pure
            # provenance shifts are excluded by diff_assertions(). Removed
            # assertions are absent from the live snapshot; their subject /
            # predicate are recovered from the pre-transition snapshot below.
            changes = diff_assertions(prev, assertions)
            touched_evidence: set[str] = set(
                changes.added_ids
            ) | set(changes.removed_ids) | set(changes.semantic_changed_ids)
            def _resolve(eid: str) -> Optional[Assertion]:
                return assertions.get(eid) or prev.get(eid)

            affected_base_bids = base_report.affected_belief_ids
            eligible_ids = frozenset(self._derived)

            selected_ids: set[str] = set()
            for bid, db in self._derived.items():
                if db.evidence_ids & touched_evidence:
                    selected_ids.add(bid)
                elif db.parent_belief_ids & affected_base_bids:
                    selected_ids.add(bid)
                elif db.rule_id == "R1_MULTI_EVIDENCE_COUPLING":
                    subject = db.params.get("subject_id", "")
                    if any(
                        (a := _resolve(eid)) is not None and a.subject_id == subject
                        for eid in touched_evidence
                    ):
                        selected_ids.add(bid)
                elif db.rule_id == "R6_CONFLICT_AND_ISOLATION":
                    subject = db.params.get("subject_id", "")
                    pred = db.params.get("predicate", "claims_state")
                    if db.params.get("mode") == "claim_consistency" and any(
                        (a := _resolve(eid)) is not None
                        and a.subject_id == subject and a.predicate == pred
                        for eid in touched_evidence
                    ):
                        selected_ids.add(bid)

            # Transitively expand: any derived belief whose parent is selected
            changed = True
            while changed:
                changed = False
                for bid, db in self._derived.items():
                    if bid not in selected_ids and db.parent_belief_ids & selected_ids:
                        selected_ids.add(bid)
                        changed = True

        # ── 2. Evaluate selected derived beliefs (targeted) ──────────────────
        with Timer() as t_reval:
            updated_derived = dict(self._derived)
            subgraph = {
                bid: self._derived[bid] for bid in selected_ids if bid in self._derived
            }
            evals_existing_targeted = 0
            resolved_view = ChainMap(updated_derived, base_view)
            for bid in _topo_order_derived(subgraph):
                spec = self._registry.get(bid)
                if spec is None:
                    continue
                evals_existing_targeted += 1
                rstate, active, conflict, expl = evaluate_rule(
                    spec, assertions, resolved_view
                )
                updated_derived[bid] = self._derived[bid].with_version_bump(
                    rstate, active, expl, conflict
                )

            # ── 3. Discover newly satisfiable beliefs (N_new), fixpoint ──────
            newly_created: dict[str, DerivedBelief] = {}
            while True:
                new_specs = self._registry.discover_newly_satisfiable(
                    assertions, updated_derived, base_resolved=base_view
                )
                if not new_specs:
                    break
                # Evaluate candidates parent-before-child so chained new
                # beliefs resolve against freshly created parents.
                stubs = {
                    s.belief_id: DerivedBelief.make(
                        s.belief_id, s.rule_id, s.params, s.evidence_ids,
                        s.parent_belief_ids, "SUPPORTED_VALID", frozenset(), "",
                    )
                    for s in new_specs
                }
                for bid in _topo_order_derived(stubs):
                    spec = self._registry.get(bid)
                    if spec is None or bid in updated_derived:
                        continue
                    rstate, active, conflict, expl = evaluate_rule(
                        spec, assertions, resolved_view
                    )
                    if rstate == "UNSUPPORTED_WITHDRAWN":
                        continue
                    db = DerivedBelief.make(
                        spec.belief_id, spec.rule_id, spec.params,
                        spec.evidence_ids, spec.parent_belief_ids,
                        rstate, active, expl, conflict,
                    )
                    updated_derived[spec.belief_id] = db
                    newly_created[spec.belief_id] = db

        # ── 4. Full comparator (reference A*_t) ──────────────────────────────
        comparison_executed = run_comparator and bool(self._derived)
        with Timer() as t_full:
            if comparison_executed:
                full_states, reference_affected, evals_full = run_full_comparator(
                    previous_derived=self._derived,
                    assertions=assertions,
                    registry=self._registry,
                    base_resolved=base_view,
                )
            else:
                full_states = {
                    bid: db for bid, db in updated_derived.items() if bid not in newly_created
                }
                reference_affected = frozenset()
                evals_full = len(self._derived)

        # ── 5. Parity check (pre-existing beliefs only; N_new shares the
        #       same discovery code path in both arms by construction) ───────
        parity_ok = all(
            updated_derived[b].research_state == full_states[b].research_state
            and updated_derived[b].storage_status == full_states[b].storage_status
            for b in self._derived
            if b in updated_derived and b in full_states
        )
        stale_errors = [
            b for b in reference_affected
            if b in updated_derived
            and updated_derived[b].storage_status == "CURRENT"
            and full_states.get(b, updated_derived[b]).storage_status != "CURRENT"
        ]

        # ── 6. Persist changed derived beliefs + state rows atomically ───────
        with Timer() as t_persist:
            changed_derived = self._delta(self._derived, updated_derived)
            # Persist whenever something changed OR a durable pending marker
            # exists (e.g. a prior derived-stage failure) so the marker is
            # always cleared by a successful evaluation, even a no-op one.
            if changed_derived or self.is_pending:
                beliefs = [
                    _to_belief(db, valid_from, valid_to, now)
                    for db in changed_derived.values()
                ]
                self._persist_derived(beliefs, list(changed_derived.values()), now)

        old_derived = self._derived
        self._derived = updated_derived
        self._prev_assertions = dict(assertions)
        version_before = {bid: db.version for bid, db in old_derived.items()}
        version_after = {bid: db.version for bid, db in self._derived.items()}

        # ── 7. Compute metrics ───────────────────────────────────────────────
        actually_changed = frozenset(
            bid for bid in changed_derived if bid in old_derived
        )
        newly_created_ids = frozenset(newly_created)
        avoided_derived = eligible_ids - frozenset(selected_ids)

        end_to_end_ms = round((time.perf_counter() - t_total_start) * 1000.0, 3)
        metrics = compute_metrics(
            eligible_ids=eligible_ids,
            selected_ids=frozenset(selected_ids),
            reference_affected_ids=reference_affected,
            newly_derived_ids=newly_created_ids,
            changed_outcome_ids=actually_changed,
            evals_existing_targeted=evals_existing_targeted,
            evals_existing_full=evals_full,
            targeted_vs_full_parity=parity_ok,
            stale_errors=stale_errors,
            version_counts_before=version_before,
            version_counts_after=version_after,
            timings={
                "source_extract_ms": None,
                "canonicalize_ms": None,
                "diff_ms": None,
                "impact_select_ms": t_impact.elapsed_ms,
                "reval_ms": t_reval.elapsed_ms,
                "persistence_ms": t_persist.elapsed_ms,
                "end_to_end_ms": end_to_end_ms,
            },
        )
        metrics.full_comparator_executed = comparison_executed
        metrics.comparator_ms = t_full.elapsed_ms if comparison_executed else None
        self._last_metrics = metrics

        return DerivedRevalidationReport(
            base_report=base_report,
            derived_affected_ids=actually_changed,
            derived_newly_created_ids=newly_created_ids,
            derived_avoided_ids=avoided_derived,
            metrics=metrics,
            derived_states=dict(self._derived),
            comparator_states=full_states,
            newly_invalidated_count=sum(
                updated_derived[bid].storage_status == "INVALIDATED"
                and old_derived[bid].storage_status != "INVALIDATED"
                for bid in actually_changed
            ),
        )

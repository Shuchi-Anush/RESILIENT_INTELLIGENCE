"""ri/revalidate.py — Targeted Revalidation Engine

When a source file or codebase changes, only the beliefs whose supporting
evidence or parent beliefs changed need revalidation. This module implements
explicit evidence-to-belief dependency reconciliation:

Phase 1 — Evidence Diffing
    Compare new assertions against the currently held assertions (by evidence_id
    and assertion content) to identify added, changed, and removed evidence.

Phase 2 — Targeted Belief Reconciliation
    1. Removed evidence: invalidate all beliefs that depended on the missing
       evidence (close valid_to, set confidence to 0.0, status to INVALIDATED).
    2. Changed evidence: re-evaluate and update beliefs that depend on modified
       evidence (advance system_to, record new version as CURRENT).
    3. Added evidence: instantiate new beliefs, register them in the DAG and
       ledger as CURRENT.
    4. Transitive propagation: walk derived beliefs to re-evaluate or
       invalidate any beliefs derived from affected parents.
    5. Untouched beliefs: all other beliefs are completely skipped.

The engine reports exact affected sets, unaffected sets, and workload counts.
"""
from __future__ import annotations

import json as _json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from ri.adapter import Assertion
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger


class IncompleteLedgerError(RuntimeError):
    """Raised when opening a ledger lacking structured assertion records."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _belief_id_for(assertion: Assertion) -> str:
    """Derive a stable belief_id from an assertion."""
    if assertion.kind == "component":
        return f"component:{assertion.subject_id}"
    return f"dependency:{assertion.evidence_id}"


def _belief_from_assertion(assertion: Assertion, valid_from: str) -> Belief:
    """Build a fresh Belief from a single Assertion."""
    if assertion.kind == "component":
        desc = (
            f"Component '{assertion.label}' exists in {assertion.source_file}"
        )
    else:
        desc = (
            f"'{assertion.label}' {assertion.predicate} '{assertion.object_label}'"
            f" (in {assertion.source_file})"
        )
    return Belief(
        belief_id=_belief_id_for(assertion),
        description=desc,
        confidence=1.0,
        evidence_ids=frozenset({assertion.evidence_id}),
        valid_from=valid_from,
        status="CURRENT",
    )


@dataclass
class RevalidationReport:
    """Summary produced by a single revalidation run.

    Attributes
    ----------
    changed_file          : the scope or file whose change triggered this run
    total_beliefs         : total beliefs registered in the DAG after reconciliation
    revalidated_count     : existing beliefs modified or re-evaluated
    avoided_count         : beliefs provably unaffected (skipped)
    invalidated_count     : beliefs whose evidence was retracted or removed
    added_count           : new beliefs introduced by newly added evidence
    revalidation_ratio    : (revalidated + invalidated + added) / total_beliefs
    affected_belief_ids   : set of all affected belief IDs
    unaffected_belief_ids : set of all untouched belief IDs
    detail                : per-belief disposition records
    """

    changed_file: str
    total_beliefs: int
    revalidated_count: int
    avoided_count: int
    invalidated_count: int = 0
    added_count: int = 0
    revalidation_ratio: float = 0.0
    affected_belief_ids: set[str] = field(default_factory=set)
    unaffected_belief_ids: set[str] = field(default_factory=set)
    detail: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        affected_total = self.revalidated_count + self.invalidated_count + self.added_count
        if self.total_beliefs > 0:
            object.__setattr__(
                self,
                "revalidation_ratio",
                round(affected_total / self.total_beliefs, 4),
            )


class RevalidationEngine:
    """Targeted revalidation engine for RI beliefs.

    Parameters
    ----------
    dag    : BeliefDAG that tracks belief → evidence and belief → derived dependencies
    ledger : BitemporalLedger for persisting belief state
    """

    def __init__(
        self,
        dag: BeliefDAG,
        ledger: BitemporalLedger,
    ) -> None:
        self._dag = dag
        self._ledger = ledger
        self._current_assertions: dict[str, Assertion] = {}
        self._last_system_time: Optional[str] = None
        self._degraded: bool = False
        self._degraded_reason: str = ""

    @property
    def degraded(self) -> bool:
        """True if post-commit in-memory sync and auto-rebuild failed."""
        return self._degraded

    @property
    def degraded_reason(self) -> str:
        return self._degraded_reason

    @property
    def last_system_time(self) -> Optional[str]:
        """The system timestamp of the most recent bootstrap or revalidation transaction.

        Returns None prior to the first bootstrap call.
        """
        return self._last_system_time

    def _next_system_time(self) -> str:
        now = _utcnow()
        if self._last_system_time is not None and self._last_system_time >= now:
            from datetime import datetime, timedelta
            dt = datetime.fromisoformat(self._last_system_time)
            now = (dt + timedelta(microseconds=100)).isoformat()
        self._last_system_time = now
        return now

    @property
    def current_assertions(self) -> dict[str, Assertion]:
        if self._degraded:
            raise RuntimeError(
                f"Engine is degraded: {self._degraded_reason}. Call load_from_ledger() to restore."
            )
        return dict(self._current_assertions)

    def bootstrap(
        self,
        assertions: list[Assertion],
        valid_time: Optional[str] = None,
    ) -> None:
        """Populate the DAG and ledger from the baseline set of assertions.

        Precondition:
          Bootstrap is strictly first-initialization-only. Calling bootstrap()
          on an already-initialized engine or a ledger that already contains active
          records raises RuntimeError. Use reconcile_evidence() / revalidate()
          to apply updates to an established baseline, or load_from_ledger() to
          restore state on a fresh engine.

        Atomic Two-Phase execution:
          Phase 1: DB writes committed as one transaction (assertions + beliefs).
          Phase 2: In-memory DAG and assertion state updated only after successful commit.
          If Phase 2 fails, automatically rebuilds from the authoritative ledger
          or enters degraded mode.
        """
        if self._last_system_time is not None or len(self._current_assertions) > 0:
            raise RuntimeError(
                "Engine is already bootstrapped. Use revalidate() to update an initialized engine, "
                "or load_from_ledger() to restore state."
            )
        if self._ledger.current_beliefs():
            raise RuntimeError(
                "Ledger already contains active beliefs. Use load_from_ledger() to restore existing state, "
                "or provide a fresh ledger for a new baseline."
            )

        prev_system_time = self._last_system_time
        now = self._next_system_time()
        valid_from = valid_time or now
        staged_assertions = list(assertions)
        staged_beliefs: list[Belief] = []
        for assertion in staged_assertions:
            b = _belief_from_assertion(assertion, valid_from)
            b.system_from = now
            staged_beliefs.append(b)

        # --- PHASE 1: ATOMIC DATABASE TRANSACTION ---
        try:
            with self._ledger.transaction():
                self._ledger.save_assertions(staged_assertions)
                for b in staged_beliefs:
                    self._ledger.upsert(b, system_time=now)
        except Exception:
            self._last_system_time = prev_system_time
            raise

        # Align engine last_system_time with SQLite committed max system_from
        max_sf_row = self._ledger._con.execute(
            "SELECT MAX(system_from) AS max_sf FROM beliefs"
        ).fetchone()
        if max_sf_row and max_sf_row["max_sf"]:
            self._last_system_time = max_sf_row["max_sf"]

        # --- PHASE 2: IN-MEMORY APPLICATION WITH AUTO-RESYNC ---
        try:
            self._dag._beliefs.clear()
            self._dag._evidence_to_beliefs.clear()
            self._dag._belief_to_derived.clear()
            for b in staged_beliefs:
                self._dag.add_belief(b)
            self._current_assertions = {a.evidence_id: a for a in staged_assertions}
            self._degraded = False
            self._degraded_reason = ""
        except Exception as exc:
            # Post-commit in-memory sync failure: attempt authoritative rehydration
            try:
                self.load_from_ledger(self._ledger)
            except Exception as recovery_exc:
                self._degraded = True
                self._degraded_reason = (
                    f"Post-commit bootstrap sync failure: {exc}; auto-rebuild failed: {recovery_exc}"
                )
                raise RuntimeError(
                    f"Database committed successfully during bootstrap, but in-memory state application and auto-rebuild failed. "
                    f"Engine is marked degraded: {self._degraded_reason}"
                ) from exc
            raise RuntimeError(
                f"Database committed successfully during bootstrap, but in-memory state application failed ({exc}). "
                f"In-memory state was automatically resynchronized from the authoritative ledger."
            ) from exc

    def load_from_ledger(
        self,
        ledger: Optional[BitemporalLedger] = None,
        allow_incomplete: bool = False,
    ) -> None:
        """Hydrate active in-memory DAG, dependency indexes, and assertion state
        from the authoritative SQLite ledger.
        """
        target_ledger = ledger or self._ledger
        self._ledger = target_ledger

        open_rows = self._ledger.current_beliefs()
        assertions = self._ledger.all_assertions()

        if open_rows and not assertions and not allow_incomplete:
            raise IncompleteLedgerError(
                "Ledger contains active beliefs but no structured assertion records. "
                "Cold restart requires persisted assertions to maintain evidence-change diffing. "
                "Pass allow_incomplete=True for read-only inspection or re-bootstrap from source."
            )

        if self._dag is None:
            self._dag = BeliefDAG()
        else:
            self._dag._beliefs.clear()
            self._dag._evidence_to_beliefs.clear()
            self._dag._belief_to_derived.clear()
        for row in open_rows:
            evidence_ids = frozenset(_json.loads(row["evidence_ids"]))
            parent_ids = (
                frozenset(_json.loads(row["parent_belief_ids"]))
                if row["parent_belief_ids"]
                else frozenset()
            )
            b = Belief(
                belief_id=row["belief_id"],
                description=row["description"],
                confidence=row["confidence"],
                evidence_ids=evidence_ids,
                valid_from=row["valid_from"],
                valid_to=row["valid_to"],
                system_from=row["system_from"],
                system_to=row["system_to"],
                status=row["status"],
                parent_belief_ids=parent_ids,
            )
            self._dag.add_belief(b)

        self._current_assertions = {a.evidence_id: a for a in assertions}

        all_sys_from = self._ledger._con.execute(
            "SELECT MAX(system_from) AS max_sf FROM beliefs"
        ).fetchone()
        if all_sys_from and all_sys_from["max_sf"]:
            self._last_system_time = all_sys_from["max_sf"]
        else:
            self._last_system_time = None

        self._degraded = False
        self._degraded_reason = ""

    def reconcile_evidence(
        self,
        new_assertions: list[Assertion],
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
    ) -> RevalidationReport:
        """Explicit state reconciliation between current assertions and new assertions.

        Compares assertions in scope (filtered by changed_file if provided),
        identifying:
          - added evidence
          - removed evidence
          - changed evidence
          - unchanged evidence
          - cross-file dangling dependency edges whose target entity was removed

        Atomic Two-Phase execution:
          Phase 1: DB writes committed as one transaction (assertions + beliefs).
          Phase 2: In-memory DAG and assertion state updated only after successful commit.
        """
        if self._degraded:
            raise RuntimeError(
                f"Engine is degraded: {self._degraded_reason}. Call load_from_ledger() to restore."
            )

        now = self._next_system_time()
        v_time = valid_time or now
        new_by_eid: dict[str, Assertion] = {a.evidence_id: a for a in new_assertions}

        # Filter scope of comparison if changed_file is specified
        if changed_file is not None:
            old_scoped = {
                eid: a
                for eid, a in self._current_assertions.items()
                if a.source_file == changed_file
            }
            new_scoped = {
                eid: a for eid, a in new_by_eid.items() if a.source_file == changed_file
            }
        else:
            old_scoped = dict(self._current_assertions)
            new_scoped = dict(new_by_eid)

        added_eids = set(new_scoped.keys()) - set(old_scoped.keys())
        removed_eids = set(old_scoped.keys()) - set(new_scoped.keys())
        common_eids = set(old_scoped.keys()) & set(new_scoped.keys())
        changed_eids = {eid for eid in common_eids if old_scoped[eid] != new_scoped[eid]}

        # Staging containers for Two-Phase commit
        staged_beliefs: list[Belief] = []
        staged_deleted_eids: set[str] = set(removed_eids)
        staged_saved_assertions: list[Assertion] = [
            new_scoped[eid] for eid in (added_eids | changed_eids)
        ]

        affected_belief_ids: set[str] = set()
        revalidated_beliefs: list[str] = []
        invalidated_beliefs: list[str] = []
        added_beliefs: list[str] = []
        detail: list[dict] = []

        # 1. Handle Removed Evidence: invalidate dependent beliefs
        for eid in sorted(removed_eids):
            for b in self._dag.beliefs_depending_on(eid):
                if b.belief_id not in affected_belief_ids:
                    inv_belief = Belief(
                        belief_id=b.belief_id,
                        description=f"{b.description} [INVALIDATED: evidence {eid} removed]",
                        confidence=0.0,
                        evidence_ids=b.evidence_ids,
                        valid_from=b.valid_from,
                        valid_to=v_time,
                        system_from=now,
                        status="INVALIDATED",
                        parent_belief_ids=b.parent_belief_ids,
                    )
                    staged_beliefs.append(inv_belief)
                    affected_belief_ids.add(b.belief_id)
                    invalidated_beliefs.append(b.belief_id)
                    detail.append({
                        "belief_id": b.belief_id,
                        "disposition": "INVALIDATED",
                        "evidence_id": eid,
                    })

        # 2. Cross-File Dependency Semantics:
        # If component symbols in changed_file were removed, invalidate dependency
        # edges from OTHER files that target those removed components.
        # Still-valid edges whose targets merely had metadata changed are retained.
        removed_component_subjects = {
            old_scoped[eid].subject_id
            for eid in removed_eids
            if old_scoped[eid].kind == "component"
        }
        if removed_component_subjects:
            for eid, a in self._current_assertions.items():
                if a.kind == "dependency" and a.object_id in removed_component_subjects:
                    if eid not in removed_eids:
                        for b in self._dag.beliefs_depending_on(eid):
                            if b.belief_id not in affected_belief_ids:
                                inv_b = Belief(
                                    belief_id=b.belief_id,
                                    description=(
                                        f"{b.description} [INVALIDATED: target component "
                                        f"'{a.object_id}' removed in {changed_file or a.source_file}]"
                                    ),
                                    confidence=0.0,
                                    evidence_ids=b.evidence_ids,
                                    valid_from=b.valid_from,
                                    valid_to=v_time,
                                    system_from=now,
                                    status="INVALIDATED",
                                    parent_belief_ids=b.parent_belief_ids,
                                )
                                staged_beliefs.append(inv_b)
                                affected_belief_ids.add(b.belief_id)
                                invalidated_beliefs.append(b.belief_id)
                                staged_deleted_eids.add(eid)
                                detail.append({
                                    "belief_id": b.belief_id,
                                    "disposition": "INVALIDATED",
                                    "evidence_id": eid,
                                    "reason": f"target component '{a.object_id}' removed",
                                })

        # 3. Handle Changed Evidence: re-evaluate and update dependent beliefs
        for eid in sorted(changed_eids):
            new_assertion = new_scoped[eid]
            for b in self._dag.beliefs_depending_on(eid):
                if b.belief_id not in affected_belief_ids:
                    updated = _belief_from_assertion(new_assertion, valid_from=v_time)
                    updated_belief = Belief(
                        belief_id=b.belief_id,
                        description=updated.description,
                        confidence=updated.confidence,
                        evidence_ids=updated.evidence_ids,
                        valid_from=v_time,
                        system_from=now,
                        status="CURRENT",
                        parent_belief_ids=b.parent_belief_ids,
                    )
                    staged_beliefs.append(updated_belief)
                    affected_belief_ids.add(b.belief_id)
                    revalidated_beliefs.append(b.belief_id)
                    detail.append({
                        "belief_id": b.belief_id,
                        "disposition": "REVALIDATED",
                        "evidence_id": eid,
                    })

        # 4. Handle Added Evidence: create new beliefs
        for eid in sorted(added_eids):
            new_assertion = new_scoped[eid]
            new_belief = _belief_from_assertion(new_assertion, valid_from=v_time)
            new_belief.system_from = now
            staged_beliefs.append(new_belief)
            affected_belief_ids.add(new_belief.belief_id)
            added_beliefs.append(new_belief.belief_id)
            detail.append({
                "belief_id": new_belief.belief_id,
                "disposition": "ADDED",
                "evidence_id": eid,
            })

        # 5. Transitive propagation for derived beliefs
        transitive_derived = self._dag.transitive_dependent_beliefs(affected_belief_ids)
        for d_belief in transitive_derived:
            if d_belief.belief_id not in affected_belief_ids:
                parents = [
                    next(
                        (sb for sb in staged_beliefs if sb.belief_id == pid),
                        self._dag.get_belief(pid),
                    )
                    for pid in d_belief.parent_belief_ids
                ]
                any_parent_inv = any(
                    p is not None and p.status == "INVALIDATED" for p in parents
                )
                if any_parent_inv:
                    inv_d = Belief(
                        belief_id=d_belief.belief_id,
                        description=f"{d_belief.description} [INVALIDATED: parent belief invalidated]",
                        confidence=0.0,
                        evidence_ids=d_belief.evidence_ids,
                        valid_from=d_belief.valid_from,
                        valid_to=v_time,
                        system_from=now,
                        status="INVALIDATED",
                        parent_belief_ids=d_belief.parent_belief_ids,
                    )
                    staged_beliefs.append(inv_d)
                    affected_belief_ids.add(d_belief.belief_id)
                    invalidated_beliefs.append(d_belief.belief_id)
                    detail.append({
                        "belief_id": d_belief.belief_id,
                        "disposition": "INVALIDATED",
                        "reason": "parent belief invalidated",
                    })
                else:
                    up_d = Belief(
                        belief_id=d_belief.belief_id,
                        description=d_belief.description,
                        confidence=d_belief.confidence,
                        evidence_ids=d_belief.evidence_ids,
                        valid_from=v_time,
                        system_from=now,
                        status="CURRENT",
                        parent_belief_ids=d_belief.parent_belief_ids,
                    )
                    staged_beliefs.append(up_d)
                    affected_belief_ids.add(d_belief.belief_id)
                    revalidated_beliefs.append(d_belief.belief_id)
                    detail.append({
                        "belief_id": d_belief.belief_id,
                        "disposition": "REVALIDATED",
                        "reason": "parent belief revalidated",
                    })

        # --- PHASE 1: ATOMIC DATABASE TRANSACTION ---
        with self._ledger.transaction():
            if staged_deleted_eids:
                self._ledger.delete_assertions(staged_deleted_eids)
            if staged_saved_assertions:
                self._ledger.save_assertions(staged_saved_assertions)
            for b in staged_beliefs:
                self._ledger.upsert(b, system_time=now)

        # Align engine last_system_time with SQLite committed max system_from
        max_sf_row = self._ledger._con.execute(
            "SELECT MAX(system_from) AS max_sf FROM beliefs"
        ).fetchone()
        if max_sf_row and max_sf_row["max_sf"]:
            self._last_system_time = max_sf_row["max_sf"]

        # --- PHASE 2: IN-MEMORY APPLICATION WITH AUTO-RESYNC ---
        try:
            for b in staged_beliefs:
                self._dag.add_belief(b)
            for eid in staged_deleted_eids:
                self._current_assertions.pop(eid, None)
            for a in staged_saved_assertions:
                self._current_assertions[a.evidence_id] = a
        except Exception as exc:
            # Post-commit in-memory sync failure: attempt authoritative rehydration
            try:
                self.load_from_ledger(self._ledger)
            except Exception as recovery_exc:
                self._degraded = True
                self._degraded_reason = (
                    f"Post-commit sync failure: {exc}; auto-rebuild failed: {recovery_exc}"
                )
                raise RuntimeError(
                    f"Database committed successfully, but in-memory state application and auto-rebuild failed. "
                    f"Engine is marked degraded: {self._degraded_reason}"
                ) from exc
            raise RuntimeError(
                f"Database committed successfully, but in-memory state application failed ({exc}). "
                f"In-memory state was automatically resynchronized from the authoritative ledger."
            ) from exc

        # Calculate unaffected beliefs
        all_bids = {b.belief_id for b in self._dag.all_beliefs()}
        unaffected_bids = all_bids - affected_belief_ids

        total = len(all_bids)
        avoided = len(unaffected_bids)

        return RevalidationReport(
            changed_file=changed_file or "global",
            total_beliefs=total,
            revalidated_count=len(revalidated_beliefs),
            avoided_count=avoided,
            invalidated_count=len(invalidated_beliefs),
            added_count=len(added_beliefs),
            affected_belief_ids=affected_belief_ids,
            unaffected_belief_ids=unaffected_bids,
            detail=detail,
        )

    def revalidate(
        self,
        target: str | list[Assertion],
        new_assertions: Optional[list[Assertion]] = None,
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
    ) -> RevalidationReport:
        """Targeted revalidation entrypoint supporting both
        `revalidate(changed_file, new_assertions)` and
        `revalidate(new_assertions, changed_file=...)`.
        """
        if isinstance(target, str):
            file_arg = target
            assertions_arg = new_assertions if new_assertions is not None else []
        elif isinstance(target, list):
            assertions_arg = target
            file_arg = new_assertions if isinstance(new_assertions, str) else changed_file
        else:
            raise TypeError(f"Unexpected target type: {type(target)}")

        return self.reconcile_evidence(assertions_arg, changed_file=file_arg, valid_time=valid_time)

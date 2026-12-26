"""ri/revalidate.py — Targeted Revalidation Engine

When a source file or codebase changes, only the beliefs whose supporting
evidence or parent beliefs changed need revalidation. This module implements
explicit evidence-to-belief dependency reconciliation:

Phase 1 — Evidence Diffing
    Compare new assertions against the currently held assertions (by evidence_id
    and assertion content) to identify added, changed, and removed evidence.

Phase 2 — Targeted Belief Reconciliation
    1. Removed evidence: record a new version with the appropriate support status.
       Change a domain interval only when evidence supplies an explicit bound.
    2. Changed evidence: rebuild direct claims and mark composite claims STALE.
    3. Added evidence: instantiate new beliefs, register them in the DAG and
       ledger as CURRENT.
    4. Transitive propagation: walk derived beliefs to re-evaluate or
       invalidate any beliefs derived from affected parents.
    5. Untouched beliefs: all other beliefs are completely skipped.

The engine reports exact affected sets, unaffected sets, and workload counts.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from ri.adapter import Assertion, diff_assertions, normalize_source_path
from ri.belief_dag import (
    Belief, BeliefDAG, BitemporalLedger, CorpusBindingError, IncompatibleLedgerError,
    LedgerBinding, _topological_order, retraction_interval, validity_interval,
)


class IncompleteLedgerError(RuntimeError):
    """Raised when opening a ledger lacking structured assertion records."""


_EXTERNAL_OBJECT_KINDS = frozenset({"external_module_stub", "external_symbol_stub"})


def _removed_endpoint(assertion: Assertion, removed_entities: set[str]) -> tuple[str, str] | None:
    if assertion.kind != "dependency":
        return None
    if assertion.subject_id in removed_entities:
        return "subject", assertion.subject_id
    if assertion.object_id in removed_entities and assertion.object_kind not in _EXTERNAL_OBJECT_KINDS:
        return "target", assertion.object_id
    return None


def _belief_id_for(assertion: Assertion) -> str:
    """Derive a stable belief_id from an assertion."""
    if assertion.kind in {"component", "concept"}:
        if assertion.evidence_id == assertion.scoped_id():
            return f"{assertion.kind}:{assertion.evidence_id}"
        return f"{assertion.kind}:{assertion.subject_id}"
    return f"dependency:{assertion.evidence_id}"


def _belief_from_assertion(
    assertion: Assertion, valid_from: str, valid_to: Optional[str] = None
) -> Belief:
    """Build a fresh Belief from a single Assertion."""
    if assertion.kind in {"component", "concept"}:
        desc = (
            f"{assertion.kind.title()} '{assertion.label}' exists in {assertion.source_file}"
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
        valid_to=valid_to,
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
    provenance_updated_count: int = 0
    provenance_updated_evidence_ids: set[str] = field(default_factory=set)
    provenance_updated_belief_ids: set[str] = field(default_factory=set)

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
        self._inspection_only = False
        # Callables invoked inside the commit transaction, after belief
        # upserts and before COMMIT. Used by the derived-belief layer to
        # atomically record a durable pending-revalidation marker.
        self._committed_revision = 0
        self.commit_hooks: list[Callable[[str, str, Optional[str]], None]] = []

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
        now = datetime.now(timezone.utc)
        recorded = self._ledger.last_recorded_time()
        if recorded:
            now = max(now, datetime.fromisoformat(recorded) + timedelta(microseconds=1))
        return now.isoformat()

    @property
    def current_assertions(self) -> dict[str, Assertion]:
        if self._degraded:
            raise RuntimeError(
                f"Engine is degraded: {self._degraded_reason}. Call load_from_ledger() to restore."
            )
        return deepcopy(self._current_assertions)

    def bootstrap(
        self,
        assertions: list[Assertion],
        valid_time: Optional[str] = None,
        *,
        valid_to: Optional[str] = None,
        binding: LedgerBinding | None = None,
    ) -> None:
        """Initialize a ledger once, including an authoritative empty baseline."""
        with self._ledger.state_operation():
            if not isinstance(assertions, list):
                raise ValueError("Bootstrap requires an authoritative assertion list")
            if self._last_system_time is not None or self._current_assertions:
                raise RuntimeError("Engine is already bootstrapped. Use revalidate() to update it.")
            if self._ledger.last_recorded_time() is not None or self._ledger.all_assertions() or self._ledger.get_binding():
                raise RuntimeError("Ledger already contains active beliefs or initialization history. Load it instead.")
            by_id = self._snapshot_by_id(assertions, bound=binding is not None)
            start, end = validity_interval(valid_time, valid_to)
            now = self._next_system_time()
            beliefs = [
                replace(_belief_from_assertion(assertion, start, end), system_from=now)
                for assertion in by_id.values()
            ]
            self._commit_state({}, by_id, beliefs, now, valid_from=start, valid_to=end, new_binding=binding)

    def load_from_ledger(
        self,
        ledger: Optional[BitemporalLedger] = None,
        allow_incomplete: bool = False,
    ) -> None:
        """Validate the complete persisted dependency graph before publishing it."""
        target = ledger or self._ledger
        with target.state_operation():
            if target.get_binding() is not None and not target.initialized():
                raise IncompleteLedgerError("Bound ledger is missing its initialization record")
            rows = target.current_beliefs()
            assertions = target.all_assertions()
            incomplete = not assertions and any(row["status"] != "INVALIDATED" for row in rows)
            if incomplete and not allow_incomplete:
                raise IncompleteLedgerError(
                    "Ledger contains active beliefs but no structured assertion records. "
                    "Pass allow_incomplete=True for read-only inspection."
                )
            beliefs = [Belief.from_row(row) for row in rows]
            version = target.last_recorded_time()
            self._dag.replace_all(beliefs)
            self._ledger = target
            self._current_assertions = {a.evidence_id: a for a in assertions}
            self._last_system_time = version
            self._inspection_only = incomplete
            self._degraded = False
            self._degraded_reason = ""

    @property
    def committed_revision(self) -> int:
        """Process-local cache generation for committed engine updates."""
        return self._committed_revision

    def _commit_state(
        self,
        previous: dict[str, Assertion],
        next_assertions: dict[str, Assertion],
        beliefs: list[Belief],
        now: str,
        *,
        valid_from: str = "",
        valid_to: Optional[str] = None,
        new_binding: LedgerBinding | None = None,
        snapshot_hash: str | None = None,
        expected_binding: LedgerBinding | None = None,
    ) -> None:
        # Reject dependency errors before touching SQL or the live indexes.
        if beliefs:
            self._dag.validate_updates(beliefs)
        with self._ledger.transaction():
            if self._ledger.get_binding() != expected_binding:
                raise CorpusBindingError("Ledger binding changed before commit")
            if new_binding is not None:
                self._ledger.set_binding(new_binding)
            self._ledger.delete_assertions(previous.keys() - next_assertions.keys())
            self._ledger.save_assertions([
                item for key, item in next_assertions.items()
                if key not in previous or previous[key].semantic_key() != item.semantic_key()
                or previous[key].provenance_key() != item.provenance_key()
            ])
            for belief in beliefs:
                self._ledger.upsert(belief, system_time=now)
            if snapshot_hash is not None:
                self._ledger.update_snapshot_lineage(snapshot_hash)
            if expected_binding is None or beliefs:
                self._ledger.mark_initialized(now)
            for hook in self.commit_hooks:
                hook(now, valid_from, valid_to)
            # Allocate and validate every index before COMMIT. Publication only
            # replaces references while the engine still owns the operation lock.
            staged_dag = self._dag.stage_updates(beliefs) if beliefs else None
        if staged_dag is not None:
            self._dag._adopt(staged_dag)
        self._current_assertions = next_assertions
        self._committed_revision += 1
        if self._last_system_time is None or beliefs:
            self._last_system_time = now

    @staticmethod
    def _snapshot_by_id(assertions: list[Assertion], *, bound: bool) -> dict[str, Assertion]:
        by_id: dict[str, Assertion] = {}
        for assertion in assertions:
            if not isinstance(assertion, Assertion):
                raise ValueError("Malformed assertion in snapshot")
            if bound:
                assertion = assertion.as_bound_assertion()
            key = assertion.evidence_id
            if bound:
                prior = by_id.get(key)
                if prior is not None and (prior.semantic_key() != assertion.semantic_key()
                                          or prior.provenance_key() != assertion.provenance_key()):
                    raise ValueError(f"Conflicting assertion records for {key}")
            # Legacy offline fixtures retain their last-record policy.
            by_id[key] = deepcopy(assertion)
        return by_id

    def reconcile_evidence(
        self,
        new_assertions: list[Assertion],
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
        *,
        valid_to: Optional[str] = None,
        snapshot_hash: str | None = None,
        expected_binding: LedgerBinding | None = None,
    ) -> RevalidationReport:
        """Apply one authoritative snapshot. None means all files in this ledger."""
        if changed_file is not None and not changed_file.strip():
            raise ValueError("File scope must be nonempty")
        if not isinstance(new_assertions, list):
            raise ValueError("Reconciliation requires an authoritative assertion list")
        with self._ledger.state_operation():
            if self._degraded:
                raise RuntimeError(f"Engine is degraded: {self._degraded_reason}")
            if self._inspection_only:
                raise IncompleteLedgerError("Incomplete ledger is open for read-only inspection")
            if self._last_system_time is None:
                raise RuntimeError("Initialize or load the ledger before reconciliation")
            if self._ledger.get_binding() != expected_binding or (snapshot_hash and expected_binding is None):
                raise CorpusBindingError("A bound reconciliation requires its verified ledger binding")
            if expected_binding is not None and changed_file is not None and normalize_source_path(changed_file) != changed_file:
                raise ValueError("Bound file scope requires an exact normalized source path")
            return self._reconcile(
                new_assertions, changed_file, *validity_interval(valid_time, valid_to),
                snapshot_hash, expected_binding,
            )

    def _reconcile(
        self, assertions: list[Assertion], changed_file: Optional[str],
        valid_from: str, valid_to: Optional[str],
        snapshot_hash: str | None, expected_binding: LedgerBinding | None,
    ) -> RevalidationReport:
        previous = self._current_assertions
        old_scope = {key: a for key, a in previous.items() if changed_file is None or a.source_file == changed_file}
        incoming = self._snapshot_by_id(assertions, bound=expected_binding is not None)
        new_scope = {key: a for key, a in incoming.items() if changed_file is None or a.source_file == changed_file}
        collisions = new_scope.keys() & (previous.keys() - old_scope.keys())
        if collisions:
            raise ValueError(f"File scope conflicts with existing evidence IDs: {sorted(collisions)}")
        # An endpoint is retracted only when the scope withdrew a known definition
        # and no definition survives in the snapshot or in retained file scopes.
        entity_kinds = {"component", "concept"}
        removed_entities = {old_scope[key].subject_id for key in old_scope.keys() - new_scope.keys()
                            if old_scope[key].kind in entity_kinds}
        dangling: dict[str, tuple[str, str]] = {}
        if removed_entities:
            removed_entities.difference_update(a.subject_id for a in incoming.values() if a.kind in entity_kinds)
            removed_entities.difference_update(a.subject_id for key, a in previous.items()
                                               if key not in old_scope and a.kind in entity_kinds)
        if removed_entities:
            for key, assertion in new_scope.items():
                if endpoint := _removed_endpoint(assertion, removed_entities):
                    raise ValueError(f"Snapshot relationship {key!r} references removed {endpoint[0]} {endpoint[1]!r}")
            for key, assertion in previous.items():
                if key in new_scope or not (endpoint := _removed_endpoint(assertion, removed_entities)):
                    continue
                replacement = incoming.get(key)
                if (key not in old_scope and endpoint[0] == "target" and replacement is not None
                        and replacement.kind == "dependency"
                        and (replacement.subject_id, replacement.predicate, replacement.object_id, replacement.source_file)
                        == (assertion.subject_id, assertion.predicate, assertion.object_id, assertion.source_file)
                        and replacement.object_kind in _EXTERNAL_OBJECT_KINDS):
                    # The accepted snapshot explicitly resolves the same occurrence
                    # to an external stub after the local target disappeared.
                    old_scope[key] = assertion
                    new_scope[key] = replacement
                else:
                    dangling[key] = endpoint
        changes = diff_assertions(old_scope, new_scope)
        removed = set(changes.removed_ids)
        added = set(changes.added_ids)
        changed = set(changes.semantic_changed_ids)
        provenance = set(changes.provenance_changed_ids)
        removed.update(dangling)
        next_assertions = {key: value for key, value in previous.items() if key not in removed}
        next_assertions.update(new_scope)

        now = self._next_system_time()
        touched = removed | added | changed
        direct = {belief.belief_id: belief for key in touched for belief in self._dag.beliefs_depending_on(key)}
        additions = {_belief_id_for(new_scope[key]): new_scope[key] for key in added}
        reached = set(direct) | set(additions)
        previous_beliefs = {b.belief_id: b for b in self._dag.transitive_dependent_beliefs(reached)}
        previous_beliefs.update(direct)
        for bid in additions:
            previous_belief = self._dag.get_belief(bid)
            if previous_belief is not None:
                previous_beliefs.setdefault(bid, previous_belief)
        affected = reached | previous_beliefs.keys()
        parents = {bid: previous_beliefs[bid].parent_belief_ids & affected if bid in previous_beliefs
                   else frozenset() for bid in affected}
        staged: dict[str, Belief] = {}
        detail: list[dict] = []
        counts = {"ADDED": 0, "INVALIDATED": 0, "REVALIDATED": 0, "STALE": 0}
        for bid in _topological_order(parents):
            old = previous_beliefs.get(bid)
            direct_keys = old.evidence_ids & touched if old else frozenset()
            evidence_id = min(direct_keys, default=None)
            if old is None:
                source = additions[bid]
                evidence_id = source.evidence_id
                new = _belief_from_assertion(source, valid_from, valid_to)
                disposition, reason = "ADDED", "Evidence introduced"
            else:
                source = next_assertions.get(evidence_id) if evidence_id else None
                if (source is not None and not old.parent_belief_ids and len(old.evidence_ids) == 1
                        and bid == _belief_id_for(source)):
                    new = _belief_from_assertion(source, valid_from, valid_to)
                    disposition = "ADDED" if evidence_id in added else "REVALIDATED"
                    reason = "Direct assertion restored" if disposition == "ADDED" else "Direct assertion changed"
                else:
                    parent_states = [staged.get(parent) or self._dag.get_belief(parent)
                                     for parent in old.parent_belief_ids]
                    remaining_direct = bool(old.evidence_ids & next_assertions.keys())
                    remaining_parent = any(parent is not None and parent.status != "INVALIDATED"
                                           for parent in parent_states)
                    if not (remaining_direct or remaining_parent):
                        endpoint = dangling.get(evidence_id) if evidence_id else None
                        if endpoint is not None:
                            why = f"{endpoint[0]} component '{endpoint[1]}' removed"
                        elif old.evidence_ids & removed:
                            why = f"evidence {min(old.evidence_ids & removed)} removed"
                        else:
                            why = "no active evidence or parent support remains"
                        start, cutoff = retraction_interval(old, valid_from or valid_to)
                        new = replace(old, status="INVALIDATED", confidence=0.0, valid_from=start, valid_to=cutoff,
                                      description=f"{old.description} [INVALIDATED: {why}]")
                        disposition, reason = "INVALIDATED", why
                    else:
                        # Without an evaluator, a composite cannot be re-proven here.
                        new = replace(old, status="STALE")
                        disposition, reason = "STALE", "Support changed; composite belief requires review"
            staged[bid] = replace(new, system_from=now, system_to=None)
            counts[disposition] += 1
            item = {"belief_id": bid, "disposition": disposition, "reason": reason}
            if evidence_id is not None:
                item["evidence_id"] = evidence_id
            detail.append(item)

        if expected_binding is not None and snapshot_hash is None:
            if touched or provenance:
                encoded = json.dumps(
                    [(a.semantic_key(), a.provenance_key()) for _, a in sorted(next_assertions.items())],
                    separators=(",", ":"), sort_keys=True,
                ).encode("utf-8")
                snapshot_hash = "assertions:" + hashlib.sha256(encoded).hexdigest()
        if touched or provenance or snapshot_hash is not None:
            self._commit_state(
                previous, next_assertions, list(staged.values()), now,
                valid_from=valid_from, valid_to=valid_to,
                snapshot_hash=snapshot_hash, expected_binding=expected_binding,
            )

        all_ids = {belief.belief_id for belief in self._dag.all_beliefs()}
        unaffected = all_ids - staged.keys()
        return RevalidationReport(
            changed_file=changed_file or "global", total_beliefs=len(all_ids),
            revalidated_count=counts["REVALIDATED"] + counts["STALE"],
            invalidated_count=counts["INVALIDATED"], added_count=counts["ADDED"],
            avoided_count=len(unaffected), affected_belief_ids=set(staged),
            unaffected_belief_ids=unaffected, detail=detail,
            provenance_updated_count=len(provenance),
            provenance_updated_evidence_ids=provenance,
            provenance_updated_belief_ids={
                belief.belief_id for key in provenance for belief in self._dag.beliefs_depending_on(key)
            } - staged.keys(),
        )

    def revalidate(
        self,
        target: str | list[Assertion],
        new_assertions: list[Assertion] | str | None = None,
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
        *,
        valid_to: Optional[str] = None,
    ) -> RevalidationReport:
        """Targeted revalidation entrypoint supporting both
        `revalidate(changed_file, new_assertions)` and
        `revalidate(new_assertions, changed_file=...)`.
        """
        if isinstance(target, str):
            file_arg = target
            if not isinstance(new_assertions, list):
                raise ValueError("File-scoped reconciliation requires an authoritative assertion list")
            assertions_arg = new_assertions
        elif isinstance(target, list):
            assertions_arg = target
            file_arg = new_assertions if isinstance(new_assertions, str) else changed_file
        else:
            raise TypeError(f"Unexpected target type: {type(target)}")

        return self.reconcile_evidence(assertions_arg, changed_file=file_arg, valid_time=valid_time, valid_to=valid_to)

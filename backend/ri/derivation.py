"""ri/derivation.py — Deterministic Derived-Belief Rule Evaluator

Implements Rules R1–R6 from the derivation-rule-contract and a
DerivationRegistry that maps belief_ids to their rule specifications.

Design constraints (from contract):
- Pure functions keyed by immutable rule_id strings (no DSL, no eval).
- Operates only on domain types: Assertion maps and resolved DerivedBelief maps.
- Invoked by RevalidationEngine after canonical assertion diffing; never by
  GraphifyAdapter or FastAPI views.
- Topological parent-before-child evaluation order enforced by caller.

Research-facing epistemic states map to storage statuses:
  SUPPORTED_VALID        -> CURRENT  (conf > 0.0)
  NEEDS_REVIEW_PARTIAL   -> STALE
  CONTRADICTED_CONFLICT  -> STALE    (conflict_flag=True)
  PROVISIONALLY_UNRESOLVED -> STALE
  UNSUPPORTED_WITHDRAWN  -> INVALIDATED (conf = 0.0)
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Mapping, Optional

from ri.adapter import Assertion

__all__ = [
    "DerivedBelief",
    "DerivationRuleId",
    "RuleSpec",
    "DerivationRegistry",
    "evaluate_rule",
    "RESEARCH_TO_STORAGE",
    "STORAGE_TO_CONFIDENCE",
]

# ── Epistemic state mappings ──────────────────────────────────────────────────

RESEARCH_TO_STORAGE: dict[str, str] = {
    "SUPPORTED_VALID":          "CURRENT",
    "NEEDS_REVIEW_PARTIAL":     "STALE",
    "CONTRADICTED_CONFLICT":    "STALE",
    "PROVISIONALLY_UNRESOLVED": "STALE",
    "UNSUPPORTED_WITHDRAWN":    "INVALIDATED",
}

STORAGE_TO_CONFIDENCE: dict[str, float] = {
    "CURRENT":     1.0,
    "STALE":       0.5,
    "INVALIDATED": 0.0,
}

_DEP_PREDICATES = frozenset({
    "calls", "indirect_call", "imports", "imports_from", "inherits", "uses"
})

_EXTERNAL_KINDS = frozenset({"external_module_stub", "external_symbol_stub"})


class DerivationRuleId(StrEnum):
    DIRECT_EXACT = "DIRECT_EXACT"
    MULTI_EVIDENCE_COUPLING = "R1_MULTI_EVIDENCE_COUPLING"
    ALTERNATIVE_SUPPORT = "R2_ALTERNATIVE_SUPPORT"
    CONJUNCTIVE_GATE = "R3_CONJUNCTIVE_GATE"
    TRANSITIVE_DERIVED_CHAIN = "R4_TRANSITIVE_DERIVED_CHAIN"
    DIAMOND_CONVERGENCE = "R5_DIAMOND_CONVERGENCE"
    CONFLICT_AND_ISOLATION = "R6_CONFLICT_AND_ISOLATION"


# ── Core domain types ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class DerivedBelief:
    """Persistent record of a derived belief and its current evaluation state."""
    belief_id: str
    rule_id: str
    params: dict[str, Any]
    evidence_ids: frozenset[str]          # declared support set (static)
    parent_belief_ids: frozenset[str]     # declared parent beliefs
    research_state: str                   # epistemic state
    storage_status: str                   # CURRENT | STALE | INVALIDATED
    confidence: float
    explanation: str
    conflict_flag: bool = False
    active_supports: frozenset[str] = field(default_factory=frozenset)
    version: int = 1

    @classmethod
    def make(
        cls,
        belief_id: str,
        rule_id: str,
        params: dict[str, Any],
        evidence_ids: frozenset[str],
        parent_belief_ids: frozenset[str],
        research_state: str,
        active_supports: frozenset[str],
        explanation: str,
        conflict_flag: bool = False,
        version: int = 1,
    ) -> "DerivedBelief":
        storage = RESEARCH_TO_STORAGE[research_state]
        return cls(
            belief_id=belief_id,
            rule_id=rule_id,
            params=params,
            evidence_ids=evidence_ids,
            parent_belief_ids=parent_belief_ids,
            research_state=research_state,
            storage_status=storage,
            confidence=STORAGE_TO_CONFIDENCE[storage],
            explanation=explanation,
            conflict_flag=conflict_flag,
            active_supports=active_supports,
            version=version,
        )

    def with_version_bump(
        self,
        research_state: str,
        active_supports: frozenset[str],
        explanation: str,
        conflict_flag: bool = False,
    ) -> "DerivedBelief":
        changed = (
            research_state != self.research_state
            or active_supports != self.active_supports
            or conflict_flag != self.conflict_flag
        )
        storage = RESEARCH_TO_STORAGE[research_state]
        return replace(
            self,
            research_state=research_state,
            storage_status=storage,
            confidence=STORAGE_TO_CONFIDENCE[storage],
            explanation=explanation,
            conflict_flag=conflict_flag,
            active_supports=active_supports,
            version=self.version + (1 if changed else 0),
        )


@dataclass(frozen=True)
class RuleSpec:
    """Immutable specification for one derived belief rule."""
    belief_id: str
    rule_id: str
    params: dict[str, Any]
    evidence_ids: frozenset[str]
    parent_belief_ids: frozenset[str]


# ── Rule evaluator ────────────────────────────────────────────────────────────

def evaluate_rule(
    spec: RuleSpec,
    assertions: Mapping[str, Assertion],
    resolved: Mapping[str, DerivedBelief],
) -> tuple[str, frozenset[str], bool, str]:
    """Evaluate one rule spec against the current assertion snapshot.

    Returns (research_state, active_supports, conflict_flag, explanation).
    Resolved contains already-evaluated beliefs (topological order guaranteed
    by caller).
    """
    bid = spec.belief_id
    rule = spec.rule_id
    params = spec.params

    # ── DIRECT_EXACT ─────────────────────────────────────────────────────────
    if rule == DerivationRuleId.DIRECT_EXACT:
        active = frozenset(e for e in spec.evidence_ids if e in assertions)
        if active:
            eid = min(active)
            return (
                "SUPPORTED_VALID", active, False,
                f"Direct claim '{bid}' holds backed by assertion '{eid}'.",
            )
        return (
            "UNSUPPORTED_WITHDRAWN", frozenset(), False,
            f"Direct claim '{bid}' withdrawn: assertion missing from active snapshot.",
        )

    # ── R1: Multi-Evidence Coupling ───────────────────────────────────────────
    if rule == DerivationRuleId.MULTI_EVIDENCE_COUPLING:
        anchor = str(params["anchor_evidence_id"])
        subject = str(params["subject_id"])
        threshold = int(params.get("min_outbound", 2))
        predicates = set(params.get("predicates", _DEP_PREDICATES))
        anchor_ok = anchor in assertions
        outbound = frozenset(
            eid for eid, a in assertions.items()
            if a.subject_id == subject
            and a.kind == "dependency"
            and a.predicate in predicates
            and a.object_id != subject
        )
        if anchor_ok and len(outbound) >= threshold:
            active = frozenset({anchor}) | outbound
            distinct_sources = len({
                assertions[e].source_file for e in active
                if e in assertions and assertions[e].source_file
            })
            return (
                "SUPPORTED_VALID", active, False,
                f"Subject '{subject}' maintains active multi-evidence dependency coupling across "
                f"{len(outbound)} distinct dependency assertion(s) in {distinct_sources} source file(s), "
                f"anchored by '{anchor}'.",
            )
        active = (frozenset({anchor}) if anchor_ok else frozenset()) | outbound
        return (
            "UNSUPPORTED_WITHDRAWN", active, False,
            f"Multi-evidence dependency coupling for '{subject}' failed: "
            f"anchor_ok={anchor_ok}, outbound_dependencies={len(outbound)} < {threshold}.",
        )

    # ── R2: Alternative Support ───────────────────────────────────────────────
    if rule == DerivationRuleId.ALTERNATIVE_SUPPORT:
        active = frozenset(e for e in spec.evidence_ids if e in assertions)
        if active:
            distinct_sources = len({
                assertions[e].source_file for e in active
                if e in assertions and assertions[e].source_file
            })
            return (
                "SUPPORTED_VALID", active, False,
                f"Claim '{bid}' remains supported by {len(active)} active "
                f"alternative assertion(s) across {distinct_sources} source file(s): {sorted(active)}.",
            )
        return (
            "UNSUPPORTED_WITHDRAWN", frozenset(), False,
            f"Claim '{bid}' withdrawn: zero active alternative supports remain.",
        )

    # ── R3 / R4 / R5: Conjunctive / Chain / Diamond ───────────────────────────
    if rule in (DerivationRuleId.CONJUNCTIVE_GATE, DerivationRuleId.TRANSITIVE_DERIVED_CHAIN,
                DerivationRuleId.DIAMOND_CONVERGENCE):
        active_e = frozenset(e for e in spec.evidence_ids if e in assertions)
        all_e_ok = spec.evidence_ids <= assertions.keys()
        parent_states = {pid: resolved.get(pid) for pid in spec.parent_belief_ids}
        any_conflict = any(
            s is not None and s.research_state == "CONTRADICTED_CONFLICT"
            for s in parent_states.values()
        )
        any_unresolved = any(
            s is not None and s.research_state == "PROVISIONALLY_UNRESOLVED"
            for s in parent_states.values()
        )
        all_p_ok = all(
            s is not None and s.research_state == "SUPPORTED_VALID"
            for s in parent_states.values()
        )
        if any_conflict:
            return (
                "CONTRADICTED_CONFLICT", active_e, True,
                f"Belief '{bid}' entered conflict due to contradicted parent dependency.",
            )
        if any_unresolved:
            return (
                "PROVISIONALLY_UNRESOLVED", active_e, False,
                f"Belief '{bid}' blocked by unresolved upstream dependency.",
            )
        if all_e_ok and all_p_ok and (spec.evidence_ids or spec.parent_belief_ids):
            return (
                "SUPPORTED_VALID", active_e, False,
                f"Rule '{rule}' satisfied for '{bid}' across "
                f"{len(spec.evidence_ids)} assertions and {len(spec.parent_belief_ids)} parents.",
            )
        return (
            "UNSUPPORTED_WITHDRAWN", active_e, False,
            f"Rule '{rule}' unsatisfied for '{bid}' (missing support or withdrawn parent).",
        )

    # ── R6: Conflict and Isolation ────────────────────────────────────────────
    if rule == DerivationRuleId.CONFLICT_AND_ISOLATION:
        mode = str(params.get("mode", "claim_consistency"))
        subject = str(params["subject_id"])

        if mode == "grounding_check":
            active = frozenset(e for e in spec.evidence_ids if e in assertions)
            if not active:
                return (
                    "UNSUPPORTED_WITHDRAWN", frozenset(), False,
                    f"No support remains for '{bid}'.",
                )
            unresolved = [
                e for e in active
                if assertions[e].confidence_tier != "EXTRACTED"
                or assertions[e].object_kind in _EXTERNAL_KINDS
            ]
            if len(unresolved) == len(active):
                return (
                    "PROVISIONALLY_UNRESOLVED", active, False,
                    f"Belief '{bid}' depends strictly on unresolved/ungrounded "
                    f"support {sorted(unresolved)}.",
                )
            return (
                "SUPPORTED_VALID", active, False,
                f"Belief '{bid}' grounded by verified assertion.",
            )

        # claim_consistency
        predicate_slot = str(params.get("predicate", "claims_state"))
        matching = sorted(
            (eid, a) for eid, a in assertions.items()
            if a.subject_id == subject and a.predicate == predicate_slot
        )
        active = frozenset(eid for eid, _ in matching)
        distinct_vals = sorted({(a.object_id or a.label) for _, a in matching})
        if len(distinct_vals) > 1:
            return (
                "CONTRADICTED_CONFLICT", active, True,
                f"Contradiction detected on '{subject}.{predicate_slot}': "
                f"mutually exclusive values {distinct_vals}.",
            )
        if len(distinct_vals) == 1:
            return (
                "SUPPORTED_VALID", active, False,
                f"Consistent single state '{distinct_vals[0]}' supported by {sorted(active)}.",
            )
        return (
            "UNSUPPORTED_WITHDRAWN", frozenset(), False,
            f"No active claims remain for '{subject}.{predicate_slot}'.",
        )

    raise ValueError(f"Unknown rule_id: {rule!r}")


# ── Registry ──────────────────────────────────────────────────────────────────

class DerivationRegistry:
    """Holds the set of active derived-belief rule specifications.

    Specs are keyed by belief_id. The registry is the single source of truth
    for which derived beliefs exist and what rules govern them. It is separate
    from BeliefDAG (persistence) and RevalidationEngine (orchestration).
    """

    def __init__(self) -> None:
        self._specs: dict[str, RuleSpec] = {}

    def register(self, spec: RuleSpec) -> None:
        self._specs[spec.belief_id] = spec

    def register_many(self, specs: list[RuleSpec]) -> None:
        for s in specs:
            self._specs[s.belief_id] = s

    def get(self, belief_id: str) -> Optional[RuleSpec]:
        return self._specs.get(belief_id)

    def all_specs(self) -> list[RuleSpec]:
        return list(self._specs.values())

    def belief_ids(self) -> frozenset[str]:
        return frozenset(self._specs)

    def specs_depending_on_evidence(self, evidence_id: str) -> list[RuleSpec]:
        """Return specs whose declared evidence_ids include this evidence_id,
        or whose R1/R6 dynamic predicates could match it."""
        return [s for s in self._specs.values() if evidence_id in s.evidence_ids]

    def specs_depending_on_belief(self, belief_id: str) -> list[RuleSpec]:
        return [s for s in self._specs.values() if belief_id in s.parent_belief_ids]

    def discover_newly_satisfiable(
        self,
        assertions: Mapping[str, Assertion],
        existing_derived: Mapping[str, DerivedBelief],
        base_resolved: Optional[Mapping[str, DerivedBelief]] = None,
    ) -> list[RuleSpec]:
        """Return specs not yet in existing_derived that are now satisfiable."""
        from collections import ChainMap
        resolved = (
            ChainMap(existing_derived, base_resolved)
            if base_resolved else existing_derived
        )
        candidates = []
        for spec in self._specs.values():
            if spec.belief_id in existing_derived:
                continue
            state, _, _, _ = evaluate_rule(spec, assertions, resolved)
            if state in ("SUPPORTED_VALID", "CONTRADICTED_CONFLICT", "PROVISIONALLY_UNRESOLVED"):
                candidates.append(spec)
        return candidates

    def auto_discover_r1(
        self,
        assertions: Mapping[str, Assertion],
        existing_derived: Mapping[str, DerivedBelief],
        min_outbound: int = 2,
    ) -> list[RuleSpec]:
        """Scan assertions for subjects with enough outbound deps to satisfy R1,
        and register + return new specs not already registered."""
        from collections import defaultdict
        outbound: dict[str, list[str]] = defaultdict(list)
        anchor_by_subject: dict[str, str] = {}
        for eid, a in assertions.items():
            if a.kind in ("component", "concept") and a.predicate == "exists":
                anchor_by_subject[a.subject_id] = eid
            elif a.kind == "dependency" and a.predicate in _DEP_PREDICATES:
                outbound[a.subject_id].append(eid)

        new_specs = []
        for subject, deps in outbound.items():
            if len(deps) < min_outbound:
                continue
            anchor = anchor_by_subject.get(subject)
            if not anchor:
                continue
            bid = f"derived:coupled:{subject}"
            if bid in self._specs or bid in existing_derived:
                continue
            spec = RuleSpec(
                belief_id=bid,
                rule_id="R1_MULTI_EVIDENCE_COUPLING",
                params={
                    "anchor_evidence_id": anchor,
                    "subject_id": subject,
                    "min_outbound": min_outbound,
                },
                evidence_ids=frozenset({anchor}),
                parent_belief_ids=frozenset(),
            )
            self._specs[bid] = spec
            new_specs.append(spec)
        return new_specs

"""ri/full_comparator.py — Independent Full-Revalidation Comparator

Implements the full-comparator-contract: evaluates every eligible pre-existing
belief in B_t using the same evaluate_rule() function as the targeted path,
with zero selector pruning. Used to establish the reference affected set A*_t
and verify targeted vs full parity.

Key invariants (from contract):
- Uses the SAME evaluate_rule() as targeted path — divergence is a bug.
- MUST NOT call BeliefDAG.beliefs_depending_on() or transitive_dependent_beliefs()
  to prune work.
- Traverses ALL beliefs in B_t in topological order.
- Records evals_existing_full = |B_t| unconditionally.
"""
from __future__ import annotations

from collections import ChainMap
from graphlib import TopologicalSorter, CycleError
from typing import Mapping, Optional

from ri.adapter import Assertion
from ri.derivation import DerivedBelief, DerivationRegistry, RuleSpec, evaluate_rule


def _topo_order(beliefs: dict[str, DerivedBelief]) -> list[str]:
    try:
        return list(TopologicalSorter({
            bid: sorted(b.parent_belief_ids & beliefs.keys())
            for bid, b in sorted(beliefs.items())
        }).static_order())
    except CycleError as exc:
        raise ValueError(f"Cycle in derived belief graph: {exc.args[1]}") from exc


def run_full_comparator(
    *,
    previous_derived: Mapping[str, DerivedBelief],
    assertions: Mapping[str, Assertion],
    registry: DerivationRegistry,
    base_resolved: Optional[Mapping[str, DerivedBelief]] = None,
) -> tuple[dict[str, DerivedBelief], frozenset[str], int]:
    """Evaluate ALL beliefs in B_t exhaustively.

    Returns:
        full_states: updated DerivedBelief map after full evaluation
        reference_affected: A*_t — beliefs whose state/supports/conflict changed
        evals_existing_full: exact count of evaluator calls on B_t
    """
    full_states: dict[str, DerivedBelief] = {}
    evals_existing_full = 0
    # Base (direct) beliefs referenced as rule parents resolve through
    # base_resolved; derived parents resolve through full_states (ChainMap
    # sees entries added earlier in this same topological pass).
    resolved_view = (
        ChainMap(full_states, base_resolved) if base_resolved else full_states
    )

    for bid in _topo_order(dict(previous_derived)):
        old = previous_derived[bid]
        spec = registry.get(bid)
        if spec is None:
            # Direct belief with no registered rule — treat as DIRECT_EXACT
            spec = RuleSpec(
                belief_id=bid,
                rule_id="DIRECT_EXACT",
                params={},
                evidence_ids=old.evidence_ids,
                parent_belief_ids=old.parent_belief_ids,
            )
        evals_existing_full += 1
        rstate, active, conflict, expl = evaluate_rule(spec, assertions, resolved_view)
        full_states[bid] = old.with_version_bump(rstate, active, expl, conflict)

    reference_affected = frozenset(
        bid for bid in previous_derived
        if (
            full_states[bid].research_state != previous_derived[bid].research_state
            or full_states[bid].active_supports != previous_derived[bid].active_supports
            or full_states[bid].conflict_flag != previous_derived[bid].conflict_flag
        )
    )
    return full_states, reference_affected, evals_existing_full

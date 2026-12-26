"""ri/metrics.py — Workload Metrics for Derived-Belief Evaluation

Records the exact metrics required by research-metrics-contract.md:
- Eligible existing beliefs (B_t)
- Selected existing beliefs (A_t)
- Executed evaluations (evals_existing, evals_total)
- Newly derived beliefs (N_new)
- Reference affected set (A*_t) from full comparator
- Precision, recall, EDA, avoided%, UBI, SBR
- Separate timing buckets: extract, canonicalize, diff, impact_select,
  reval, persistence (end-to-end)

No measurements are fabricated. Timings are wall-clock via time.perf_counter().
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class EvalMetrics:
    """Immutable snapshot of one transition's workload metrics."""

    # Population counts
    eligible_existing_count: int = 0       # |B_t|
    selected_existing_count: int = 0       # |A_t|
    evals_existing_targeted: int = 0       # actual evaluator calls on B_t (targeted)
    evals_existing_full: int = 0           # actual evaluator calls on B_t (full)
    newly_derived_count: int = 0           # |N_new|

    # Correctness
    reference_affected_ids: frozenset[str] = field(default_factory=frozenset)  # A*_t
    selected_existing_ids: frozenset[str] = field(default_factory=frozenset)   # A_t
    newly_derived_ids: frozenset[str] = field(default_factory=frozenset)
    changed_outcome_ids: frozenset[str] = field(default_factory=frozenset)
    avoided_ids: frozenset[str] = field(default_factory=frozenset)

    # Derived metrics (computed in post_init)
    affected_set_precision: Optional[float] = None
    affected_set_recall: Optional[float] = None
    empty_set_detection_accuracy: Optional[float] = None
    avoided_existing_pct: Optional[float] = None
    stale_belief_rate: float = 0.0
    unaffected_belief_invariance: float = 1.0
    targeted_vs_full_parity: bool = True

    full_comparator_executed: bool = False
    comparator_ms: Optional[float] = None

    # Timing (ms)
    source_extract_ms: Optional[float] = None
    canonicalize_ms: Optional[float] = None
    diff_ms: Optional[float] = None
    impact_select_ms: Optional[float] = None
    reval_ms: Optional[float] = None
    persistence_ms: Optional[float] = None
    end_to_end_ms: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "eligible_existing_count": self.eligible_existing_count,
            "selected_existing_count": self.selected_existing_count,
            "evals_existing_targeted": self.evals_existing_targeted,
            "evals_existing_full": self.evals_existing_full,
            "newly_derived_count": self.newly_derived_count,
            "reference_affected_count": len(self.reference_affected_ids),
            "changed_outcome_count": len(self.changed_outcome_ids),
            "avoided_count": len(self.avoided_ids),
            "affected_set_precision": self.affected_set_precision,
            "affected_set_recall": self.affected_set_recall,
            "empty_set_detection_accuracy": self.empty_set_detection_accuracy,
            "avoided_existing_pct": self.avoided_existing_pct,
            "stale_belief_rate": self.stale_belief_rate,
            "unaffected_belief_invariance": self.unaffected_belief_invariance,
            "targeted_vs_full_parity": self.targeted_vs_full_parity,
            "full_comparator_executed": self.full_comparator_executed,
            "timings_ms": {
                "comparator_ms": self.comparator_ms,
                "source_extract_ms": self.source_extract_ms,
                "canonicalize_ms": self.canonicalize_ms,
                "diff_ms": self.diff_ms,
                "impact_select_ms": self.impact_select_ms,
                "reval_ms": self.reval_ms,
                "persistence_ms": self.persistence_ms,
                "end_to_end_ms": self.end_to_end_ms,
            },
        }


def compute_metrics(
    *,
    eligible_ids: frozenset[str],
    selected_ids: frozenset[str],
    reference_affected_ids: frozenset[str],
    newly_derived_ids: frozenset[str],
    changed_outcome_ids: frozenset[str],
    evals_existing_targeted: int,
    evals_existing_full: int,
    targeted_vs_full_parity: bool,
    stale_errors: list[str],
    version_counts_before: dict[str, int],
    version_counts_after: dict[str, int],
    timings: dict[str, Optional[float]] | None = None,
) -> EvalMetrics:
    """Compute all metrics from raw population sets. No fabrication."""
    avoided_ids = eligible_ids - selected_ids

    # Precision: |A_t ∩ A*_t| / |A_t|
    if selected_ids:
        precision = len(selected_ids & reference_affected_ids) / len(selected_ids)
    else:
        precision = None

    # Recall: |A_t ∩ A*_t| / |A*_t|
    if reference_affected_ids:
        recall = len(selected_ids & reference_affected_ids) / len(reference_affected_ids)
    else:
        recall = None

    # EDA: only meaningful when A*_t is empty
    if not reference_affected_ids:
        eda = 1.0 if not selected_ids else 0.0
    else:
        eda = None

    # Avoided %
    if eligible_ids:
        avoided_pct = round((len(eligible_ids) - evals_existing_targeted) / len(eligible_ids) * 100.0, 2)
    else:
        avoided_pct = None

    # SBR: stale belief rate
    sbr = (len(stale_errors) / len(reference_affected_ids)) if reference_affected_ids else 0.0

    # UBI: unaffected belief invariance
    unaffected_true = eligible_ids - reference_affected_ids
    if unaffected_true:
        ubi = sum(
            1 for b in unaffected_true
            if version_counts_after.get(b, 0) == version_counts_before.get(b, 0)
        ) / len(unaffected_true)
    else:
        ubi = 1.0

    t = timings or {}
    return EvalMetrics(
        eligible_existing_count=len(eligible_ids),
        selected_existing_count=len(selected_ids),
        evals_existing_targeted=evals_existing_targeted,
        evals_existing_full=evals_existing_full,
        newly_derived_count=len(newly_derived_ids),
        reference_affected_ids=reference_affected_ids,
        selected_existing_ids=selected_ids,
        newly_derived_ids=newly_derived_ids,
        changed_outcome_ids=changed_outcome_ids,
        avoided_ids=avoided_ids,
        affected_set_precision=precision,
        affected_set_recall=recall,
        empty_set_detection_accuracy=eda,
        avoided_existing_pct=avoided_pct,
        stale_belief_rate=sbr,
        unaffected_belief_invariance=ubi,
        targeted_vs_full_parity=targeted_vs_full_parity,
        source_extract_ms=t.get("source_extract_ms"),
        canonicalize_ms=t.get("canonicalize_ms"),
        diff_ms=t.get("diff_ms"),
        impact_select_ms=t.get("impact_select_ms"),
        reval_ms=t.get("reval_ms"),
        persistence_ms=t.get("persistence_ms"),
        end_to_end_ms=t.get("end_to_end_ms"),
    )


class Timer:
    """Simple context-manager wall-clock timer."""
    def __init__(self) -> None:
        self.elapsed_ms: float = 0.0
        self._start: float = 0.0

    def __enter__(self) -> "Timer":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_) -> None:
        self.elapsed_ms = round((time.perf_counter() - self._start) * 1000.0, 3)

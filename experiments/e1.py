"""Dec 25 E1. Synthetic two-input ring only. Derived compute and database wall time are distinct."""
import argparse
from contextlib import closing
import json
import statistics
import time

from trial import prepare, save


def summary(samples):
    q1, _, q3 = statistics.quantiles(samples, n=4, method="inclusive") if len(samples) > 1 else samples * 3
    return {"n": len(samples), "median": statistics.median(samples),
            "iqr": q3 - q1 if len(samples) > 1 else None, "raw": samples}


def make_assertions(n):
    from ri.adapter import Assertion
    return [Assertion(
        subject_id=f"mod_{i}", label=f"mod_{i}.py", source_file=f"mod_{i}.py",
        kind="component", predicate="exists", evidence_id=f"mod_{i}:exists@mod_{i}.py",
        subject_kind="module", source_locations=("L1",), confidence_tier="EXTRACTED",
        upstream_origin="ast", context="definition", confidence_calibrated=False,
        support_records=({"source_file": f"mod_{i}.py", "source_location": "L1",
                          "confidence_tier": "EXTRACTED", "upstream_origin": "ast",
                          "context": "definition", "confidence_score": 0.0},)) for i in range(n)]


def trial(db, n):
    from ri.belief_dag import BeliefDAG, BitemporalLedger
    from ri.derivation import DerivationRegistry, RuleSpec
    from ri.derived_engine import DerivedBeliefEngine
    from ri.full_comparator import run_full_comparator
    from ri.revalidate import RevalidationEngine

    with closing(BitemporalLedger(db)) as ledger:
        base = RevalidationEngine(BeliefDAG(), ledger)
        registry = DerivationRegistry()
        rows = make_assertions(n)
        base.bootstrap(rows, valid_time="2026-12-24T00:00:00Z")
        expected = {}
        for i in range(n):
            key = f"derived:alt:{i}"
            source_ids = frozenset(rows[j].evidence_id for j in (i, (i + 1) % n))
            registry.register(RuleSpec(key, "R2_ALTERNATIVE_SUPPORT", {}, source_ids, frozenset()))
            expected[key] = source_ids - {rows[0].evidence_id}
        engine = DerivedBeliefEngine(base, registry)
        engine.bootstrap_derived(valid_from="2026-12-24T00:00:00Z")
        previous = engine.derived_beliefs
        assert len(previous) == n
        after = rows[1:]
        evidence = {a.evidence_id: a for a in after}
        start = time.perf_counter_ns()
        report = engine.reconcile(after, changed_file="mod_0.py", valid_time="2026-12-25T00:00:00Z",
                                  run_comparator=False)
        end = time.perf_counter_ns()
        # The disabled comparator's synthetic metrics are deliberately ignored.
        full_start = time.perf_counter_ns()
        states, affected, count = run_full_comparator(previous_derived=previous, assertions=evidence,
                                                      registry=registry)
        full_end = time.perf_counter_ns()
        m = report.metrics
        assert count == n and m.evals_existing_targeted == 2 and not m.newly_derived_ids
        assert affected == m.selected_existing_ids == {"derived:alt:0", f"derived:alt:{n-1}"}
        assert states.keys() == report.derived_states.keys() == expected.keys()
        for key, supports in expected.items():
            actual = report.derived_states[key]
            assert actual == states[key] and actual.active_supports == supports
            assert actual.research_state == "SUPPORTED_VALID" and actual.storage_status == "CURRENT"
            assert not actual.conflict_flag and actual.version == previous[key].version + (key in affected)
        assert not engine.is_pending
        return {"select_ms": m.impact_select_ms, "revalidate_ms": m.reval_ms,
                "targeted_compute_ms": m.impact_select_ms + m.reval_ms,
                "derived_persist_ms": m.persistence_ms,
                "reconcile_including_base_and_commit_ms": (end - start) / 1e6,
                "full_compute_ms": (full_end - full_start) / 1e6,
                "selected": sorted(affected), "targeted": m.evals_existing_targeted, "full": count,
                "parity": True, "support_oracle": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 500, 1000, 2000])
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if min(args.sizes) < 3 or len(set(args.sizes)) != len(args.sizes) or args.trials < 1:
        parser.error("Use distinct ring sizes >=3 and positive trials")
    smoke = args.sizes == [8] and args.trials == 1
    work = prepare("e1", smoke=smoke)
    results = []
    for n in args.sizes:
        samples = []
        for i in range(args.trials + 1):
            row = trial(work / f"{n}-{i}.db", n)
            save(work / f"{n}-{i}.json", {**row, "warmup": i == 0})
            if i:
                samples.append(row)
        stats = {k: summary([r[k] for r in samples]) for k in samples[0] if k.endswith("_ms")}
        results.append({"eligible": n, "targeted": 2, "full": n, "avoided_pct": 100 * (n-2) / n,
                        "parity_all": True, "timings": stats})
        print(json.dumps(results[-1]), flush=True)
    save(work / "summary.json", {"experiment": "synthetic_engine_only_scaling", "smoke_only": smoke, "warmups_per_size": 1,
                                 "trials_per_size": args.trials, "results": results})


if __name__ == "__main__":
    main()


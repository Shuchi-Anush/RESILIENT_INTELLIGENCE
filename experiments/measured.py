"""Time the existing E2 comparator independently without changing E2 or RI."""
from time import perf_counter_ns
from unittest.mock import patch
import e2


def measure(api, work, engine, prefix, label, day):
    from ri import derived_engine
    compare = derived_engine.run_full_comparator
    samples = []

    def measured(*args, **kwargs):
        start = perf_counter_ns()
        result = compare(*args, **kwargs)
        samples.append((perf_counter_ns() - start)/1e6)
        return result

    with patch.object(derived_engine, "run_full_comparator", measured):
        row = original(api, work, engine, prefix, label, day)
    elapsed, = samples
    return {**row, "instrumented_full_comparator_ms": elapsed}


if __name__ == "__main__":
    original = e2.transition
    with patch.object(e2, "transition", measure):
        e2.main()

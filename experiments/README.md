# Reproducible research checks

From the proposed product root, after installing the isolated Python 3.12.16 profile with Graphify 0.9.133, run one command at a time. Use PowerShell. Keep Docker and inference idle and avoid competing builds. Each command creates a fresh, exclusive UTC run directory under `experiments/runs`. No previous result is replaced.

```powershell
$env:PYTHONHASHSEED = '0'
& .\backend\.venv\Scripts\python.exe -B .\experiments\e1.py --sizes 8 --trials 1
& .\backend\.venv\Scripts\python.exe -B .\experiments\e2.py --smoke
```

The functional smoke guard requires 0.75 GiB available for the tiny E1 case, 1 GiB for E2. Use the full benchmark commands with at least 2.5 GiB free and an idle machine. Run them sequentially. Do not cite smoke timings as benchmark performance.

```powershell
& .\backend\.venv\Scripts\python.exe -B .\experiments\e1.py
& .\backend\.venv\Scripts\python.exe -B .\experiments\e2.py
```

## Measurement boundaries

- E1 adapts the earlier Dec 25 scaling harness. The only intervention is dropping module 0 from an R2 ring of N modules and N derived claims. The independent expected outcome is two changed supports, no change of truth, and N−2 unaltered claim versions. One warmup per size precedes five measured trials at N = 100, 500, 1,000 and 2,000 by default. Each uses a new SQLite ledger. Trial zero stays visible and is excluded from summaries. IQR uses inclusive quartiles.
- Targeted reconcile runs with the internal comparator **off**. Its disabled-comparator parity flag and affected-set fields supply no evidence. A separately timed exhaustive pass on the same prior claims and new assertions checks full state equality. Compare selection plus revalidation with exhaustive computation only as distinct compute paths. The former includes discovery and the latter reference-change accounting. Derived persistence, reconcile wall time including base commit, and workload counts have separate fields. There is no matched full database-write timing, general DAG scaling test, break-even result or speedup claim.
- E2 adapts the RI-018B transition probe and RI-ACCEPT-132 Stage C approach. It requires the original offline Git objects reachable from the local repository. The disposable source is the ten tracked top-level Python files under `ri/` and `tests/` at revision `db44b43ece7cc1aa23ab096212e7f62d72925c32` (143,529 bytes). Everything else, including dirty files and the historical vendor, is excluded. Input is never executed. A fresh process-local FastAPI TestClient runs the product's normal index and refresh jobs with isolated storage and one extraction worker. The experimental copy of the backend is byte checked to respect the product's internal write confinement.
- E2 records the no-op, unrelated helper, new cross-file call, one provider deletion with caller redirection, exact restoration and syntax-error rollback. The independent structural key is Python AST top-level definitions of `run_graphify_extract` and `run_graphify_update` in `ri/live_pipeline.py`, plus unaliased, directly named calls in that module and `ri/live_demo.py`. Each call is scoped by file, source line and provider. False positives and negatives appear separately for each snapshot. Correctness over this selected slice cannot establish whole-repository accuracy.
- The R2 rule's alternative supports are the two provider existence assertions. Independent support and temporal checks are distinct from the exhaustive comparator, which uses the same evaluator. Existing evaluations are instrumented directly. Newly discovered claims are separate. The API test includes an application reopen, not an OS reboot. Poll wall time includes comparator execution, presentation, scheduling, transport and 100 ms polling. The application uses forced structural extraction for these updates. This is not a warm-incremental parity experiment or an agent-performance test.
- Read each run's `run.json`, `source.json`, raw trial or operation records and `summary.json` together. Inspect structural differences even when the run exited successfully. Failure or missing summary leaves an incomplete run. No result establishes independent human sign-off. Never mix different source hashes or merge separate attempts into a single run.

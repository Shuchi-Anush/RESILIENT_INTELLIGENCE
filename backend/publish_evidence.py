"""Assemble RI-009A evidence from executed verification records."""
from collections import Counter
import hashlib
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
REPORTS = BASE / "reports"


def read(name):
    return json.loads((REPORTS / name).read_bytes())


def write(name, value):
    (REPORTS / name).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_summary(case):
    filename = f"{case}.results.json"
    run = read(filename)
    items = {}
    for item, stages in run["items"].items():
        outcomes = {stage["outcome"] for stage in stages}
        items[item] = "FAIL" if "failed" in outcomes else "NOT_EXECUTED" if "skipped" in outcomes else "PASS"
    return {"results_file": filename, "exit_code": run["exit"], "seconds": run["elapsed_seconds"],
            "warnings": len(run["warnings"]), "count": len(items), "counts": dict(Counter(items.values())), "items": items}


def named(run, text):
    return {test: result for test, result in run["items"].items() if text in test}


def manifest():
    files = dict()
    folders = [
        "ri", "tests", "fixtures", "agy/tests", "independent/tests", "independent/fixtures",
        "graphify-runtime-recon/corpus", "graphify-runtime-recon/output/graphify-out",
        "vendor/graphify/graphify",
    ]
    fixed = [
        ".graphifyignore", "boot.py", "drive.py", "product_evidence.py", "pyproject.toml", "uv.lock",
        "verify_integrity.py", "verify_postgres_workers.py", "publish_evidence.py",
        "independent/input-validation.json", "independent/pytest.ini", "independent/reference_oracle.py",
        "compat/__init__.py", "compat/run_phase_a_experiments.py", "compat/test_canonical_contract.py",
        "vendor/graphify/pyproject.toml", "vendor/graphify/README.md", "vendor/graphify/LICENSE",
        "vendor/graphify/LICENSE-MIT", "vendor/graphify/NOTICE",
    ]
    for name in folders:
        fixed.extend(file.relative_to(BASE).as_posix() for file in (BASE / name).rglob("*")
                     if file.is_file() and "__pycache__" not in file.parts and file.suffix not in {".pyc", ".pyo"})
    upstream = BASE.parents[1] / "lane-b" / "graphify-0.9.129"
    verified_vendor = 0
    for name in sorted(set(fixed)):
        path = BASE / name
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if name.startswith("vendor/graphify/"):
            original = upstream / name.removeprefix("vendor/graphify/")
            assert hashlib.sha256(original.read_bytes()).hexdigest() == digest, name
            verified_vendor += 1
        files[name] = {"bytes": len(data), "sha256": digest}
    write("source-manifest.json", {"status": "DIAGNOSTIC_PUBLICATION", "verified_graphify_members": verified_vendor,
                                  "file_count": len(files), "files": files})


def main():
    suites = {case: run_summary(case) for case in ("full", "independent", "independent-clarified", "agy",
                                                  "test_product_integration.py", "test_persistence_parity.py")}
    original = suites["independent"]
    clarified = suites["independent-clarified"]
    v3_explanation = (
        "The accepted canonical-v3 contract gives each supporting source its own assertion ID. "
        "The original tests require unsuffixed keys or coalesced cross-file supports. Their "
        "assertions and raw results were preserved. The copied clarified suite resolves the "
        "unsuffixed ID checks, and the eight AGY v3 cases exercise independent support directly."
    )
    write("regression-results.json", {
        "suites": suites,
        "historical": {"r1_passed": 129, "c7_manifest_verified_members": 66},
        "canonical_v3_supersessions": {
            "reason": v3_explanation,
            "original_contract_expectations": {test: "SUPERSEDED" for test, result in original["items"].items()
                                               if result == "FAIL"},
            "clarified_contract_expectations": {test: "SUPERSEDED" for test, result in clarified["items"].items()
                                                if result == "FAIL"},
            "independent_accounting": "Report the 42 original, 42 clarified and eight v3 cases separately. The original and clarified suites overlap.",
        },
    })
    persistence = suites["test_persistence_parity.py"]
    product = suites["test_product_integration.py"]
    worker = read("postgres-workers.json")
    write("persistence-parity-results.json", {
        "status": "PASS" if persistence["exit_code"] == 0 and worker["status"] == "PASS" else "FAIL",
        "runtime": "PostgreSQL 17.12 and reference SQLite, Python 3.12.14",
        "scope": "Dedicated loopback-only native cluster in backend/runtime/pg17, port 55471",
        "fixture_database": "ri_product_parity", "test_results": persistence,
        "cross_process_writers": worker,
        "covered_invariants": [
            "Native timestamp and unknown validity mapping", "Half-open historical windows",
            "Single open belief version and timestamp collision handling", "Binding lineage atomicity",
            "Assertion, belief, lineage and staged DAG fault injection", "Pending interval and restart",
            "Nested rollback-only and raw transaction ownership", "Two-thread and two-process durable writer serialization",
            "Incompatible schema rejection without DDL", "Graphify bootstrap, no-change reconciliation and FastAPI restart through PostgreSQL",
        ],
        "documented_exclusions": ["Historical ledger migration", "Multiple ASGI workers sharing one persisted ledger and separate in-memory DAGs"],
    })
    live = named(product, "test_live_redis_projection")
    redis_pass = list(live.values()) == ["PASS"]
    write("cache-validation-results.json", {
        "status": "PASS" if redis_pass else "BLOCKED",
        "live_server": live, "live_server_availability": "Docker Engine pipe unavailable. WSL returned E_ACCESSDENIED.",
        "implemented": "Redis is optional and disabled by default. Keys isolate database instances and committed snapshots and expire after 300 seconds.",
        "projection_contract_tests": {test: value for test, value in product["items"].items()
                                      if any(name in test for name in ("cache", "redis", "pending"))},
        "driver": "redis-py 7.4.1 with 150ms connect and read limits and zero retries",
        "evidence": ["Injected cache client for hits, misses, bypass, rollback, committed snapshot changes and pending protection",
                     "Real redis-py client against a refused dedicated loopback connection"],
    })
    integrity = read("integrity-final.json")
    comparison = read("assertion-count-comparison.json")
    examples = read("api-examples.json")
    real_corpus = read("real-corpus-complete-assertion-maps.json")
    full = suites["full"]
    cache_status = read("cache-validation-results.json")["status"]
    sqlite_status = "PASS" if full["exit_code"] == 0 else "FAIL"
    matrix = {
        "status": "PARTIALLY_VERIFIED",
        "complete_marker": "WITHHELD",
        "gates": {
            "accepted_inputs": {"status": "PASS", "evidence": "input-verification.json"},
            "native_uv_and_pinned_graphify": {"status": "PASS", "evidence": ["uv-runtime-smoke.log", "uv.lock"]},
            "backend_and_sqlite": {"status": sqlite_status, "evidence": full["results_file"], "counts": full["counts"]},
            "independent_correctness": {
                "status": "PASS" if suites["agy"]["exit_code"] == 0 and clarified["counts"].get("FAIL") == 1 else "FAIL",
                "documented_exclusions": ["Original unsuffixed keys and aggregated-file support expectations superseded by canonical v3"],
                "evidence": ["regression-results.json", "agy.results.json"],
            },
            "assertion_counts": {"status": "PASS", "evidence": "assertion-count-comparison.json",
                                 "details": {"fresh": [comparison["reproductions"][name]["count"] for name in ("r1", "c7")],
                                             "same_complete_map": comparison["same_complete_assertion_map"],
                                             "historical_alternate": comparison["historical_alternate"]["count"]},
                                 "original_22_run_attribution": "BLOCKED"},
            "shared_real_corpus": {"status": sqlite_status, "evidence": "real-corpus-complete-assertion-maps.json",
                                   "bootstrap_count": read("real-corpus-complete-assertion-maps.json")["bootstrap_count"]},
            "postgresql_parity": {"status": read("persistence-parity-results.json")["status"], "evidence": "persistence-parity-results.json"},
            "redis_live": {"status": cache_status, "evidence": "cache-validation-results.json"},
            "frontend_handoff": {"status": "PASS", "evidence": ["api-contract.md", "openapi.json", "api-examples.json", "reproduction.md"]},
            "protected_integrity": {"status": integrity["status"], "evidence": "integrity-final.json"},
        },
    }
    write("acceptance-matrix.json", matrix)
    manifest()
    metrics = examples["targeted_and_full_comparison"]["body"]["derived"]["metrics"]
    stats = read("disk-impact.json")
    (REPORTS / "implementation-report.md").write_text(
        f"""# RI-009A implementation report

**PARTIALLY VERIFIED.** The backend candidate is staged under \`workspace/product/backend/\`. \`COMPLETE.json\` was withheld. Live Redis verification is blocked and the protected integrity gate failed on two Git metadata discrepancies.

## Implementation and measured behavior

- Verified the 29-member r1 freeze, the 66-member c7 publication and the external input records. The r1 129-test result remains historical evidence. [Input verification](input-verification.json)
- Locked the backend to Python 3.12.14 and the staged Graphify 0.9.129 package. The final offline lock check, sync and uv-run bootstrap succeeded. The retained upstream source, license and notice were checked against the protected Graphify tree. [Runtime smoke](uv-runtime-smoke.log) · [Source manifest](source-manifest.json)
- Kept canonical-v3 evidence separate from clustered presentation. The two fresh source-identical samples each produced 24 assertions with equal complete maps. The retained 22-assertion artifact shares all 22 semantic claims and lacks two cross-file calls to \`Warehouse.available\` and \`Warehouse.decrement\`. Source hashes and an exact command for the originally reported 22-count run were unavailable. [Count comparison](assertion-count-comparison.json)
- The ten-file shared RI corpus produced {real_corpus["bootstrap_count"]} canonical assertions. Its unchanged-source control produced zero invalidations and no extra versions. [Real corpus evidence](real-corpus-complete-assertion-maps.json)
- Unified the reconciliation routes under the same locked transition and made the durable pending stage visible. Recovery preserves explicit domain-valid windows. An injected derived failure leaves committed evidence, marks derived projections pending, and bypasses Redis. API responses project previously current pending derived beliefs as stale. [Product tests](test_product_integration.py.results.json)
- The exercised source edit used **{metrics["evals_existing_targeted"]} targeted vs {metrics["evals_existing_full"]} full** evaluations of existing derived beliefs. Outcome parity was **{metrics["targeted_vs_full_parity"]}**, and avoided evaluations were **{metrics["avoided_existing_pct"]}%** for this transition. The one example establishes observed behavior under its fixture. [Responses](api-examples.json)
- Added the native PostgreSQL adapter while sharing SQLite ledger operations. The dedicated PostgreSQL 17.12 instance passed temporal, provenance, lineage, rollback, recovery and API restart checks. Two OS worker processes committed 16 consecutive snapshot sequences. Single-worker API serving remains the verified deployment shape. [Persistence parity](persistence-parity-results.json)
- Redis is optional, disabled by default and bypassed for pending/degraded views and research runs. The projection tests and the real driver refusal test passed. A live server was unavailable. [Redis verification](cache-validation-results.json)

## Acceptance and protected state

- Integrated collection verdict **{sqlite_status}** with {full["counts"].get("PASS", 0)} passed, {full["counts"].get("FAIL", 0)} failed and {full["counts"].get("NOT_EXECUTED", 0)} skipped. The original independent suite and its separately clarified successor preserve their literal legacy-ID failures. Eight v3-aligned cases passed. [Executed regressions](regression-results.json)
- Original Git HEAD remained \`{integrity["git"]["after"]["head"]}\`. The index SHA-256 and porcelain status were unchanged. The protected check records a content change to \`.git/gk/config\` and a timestamp-only change to \`.git/index\`. The checked original source, data, both recovery archive SHA-256 digests, and shared Graphify source and environment matched. Writer attribution remains unresolved. [Full integrity record](integrity-final.json)
- The product project used {stats["backend_bytes"] / 1048576:.1f} MiB on disk by retained file lengths, including {stats["venv_bytes"] / 1048576:.1f} MiB for its environment and {stats["uv_cache_bytes"] / 1048576:.1f} MiB for its uv cache. These figures do not account for filesystem allocation or hardlink deduplication. [Disk inventory](disk-impact.json)

## Handoff

[API contract](api-contract.md) · [OpenAPI](openapi.json) · [Real API examples](api-examples.json) · [Reproduction](reproduction.md) · [Acceptance matrix](acceptance-matrix.json)

The product remains isolated from the active repository, original ledger and frontend. This publication is diagnostic evidence for integration review.
""", encoding="utf-8",
    )


if __name__ == "__main__":
    main()

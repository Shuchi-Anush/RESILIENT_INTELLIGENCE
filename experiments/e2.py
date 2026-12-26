"""E2. Scoped API transitions over tracked Python code, adapted from RI-018B and RI-ACCEPT-132."""
import ast
from hashlib import sha256
import argparse

import re
import subprocess
from time import monotonic, sleep
from urllib.parse import quote
from unittest.mock import patch

from trial import HERE, prepare, save

REVISION = "db44b43ece7cc1aa23ab096212e7f62d72925c32"
PROVIDER = "ri/live_pipeline.py"
CLIENT = "ri/live_demo.py"
RULE = "derived:e2:alternative"
NAMES = {"run_graphify_extract", "run_graphify_update"}


def checkout(origin):
    """Read Git objects only. No filters, refs, hooks, working-tree edits or checkout of private data."""
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(HERE), *args])
    names = git("ls-tree", "-r", "--full-tree", "--name-only", REVISION, "ri", "tests").decode().splitlines()
    selected = [p for p in names if re.fullmatch(r"(ri|tests)/\w+\.py", p)]
    assert len(selected) == 10
    files = {p: git("cat-file", "blob", f"{REVISION}:{p}") for p in selected}
    for name, data in files.items():
        (origin / name).parent.mkdir(exist_ok=True)
        (origin / name).write_bytes(data)
    return files


def inventory(files):
    return {p: {"sha256": sha256(b).hexdigest(), "bytes": len(b)} for p, b in files.items()}


def key(files):
    """Independent structural reference. Only unaliased calls to two local, unshadowed functions."""
    sites, definitions = set(), set()
    for path in (PROVIDER, CLIENT):
        tree = ast.parse(files[path], path)
        if path == PROVIDER:
            definitions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in NAMES}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in NAMES:
                sites.add((path, f"L{n.lineno}", n.func.id))
    return definitions, sites


def ordered(rows):
    return sorted(rows, key=lambda r: r["evidence_id"])


def structural(rows, reference):
    defs, wanted = reference
    actual = set()
    ids = {}
    for row in rows:
        name = row["label"].split("(")[0].split(".")[-1]
        if row["predicate"] == "exists" and row["source_file"] == PROVIDER and name in NAMES:
            assert name not in ids
            ids[name] = row["subject_id"]
    for row in rows:
        if row["predicate"] == "calls" and row["source_file"] in {PROVIDER, CLIENT}:
            name = next((n for n, i in ids.items() if i == row["object_id"]), None)
            if name:
                for site in row["support_records"]:
                    actual.add((site["source_file"], site["source_location"], name))
    return {"expected_definitions": sorted(defs), "actual_definitions": ids, "expected_calls": sorted(wanted),
            "actual_calls": sorted(actual), "true_positive": len(actual & wanted),
            "false_positive": sorted(actual - wanted), "false_negative": sorted(wanted - actual)}


def mutations(files):
    yield "no-op", files
    other = {**files, "ri/demo.py": files["ri/demo.py"] + b"\ndef standalone_note():\n    return 'doc'\n"}
    yield "unrelated", other
    change = other[CLIENT].replace(b"from ri.live_pipeline import LiveGraphifyPipeline",
                                  b"from ri.live_pipeline import LiveGraphifyPipeline, run_graphify_extract")
    change = change.replace(b"pipeline = LiveGraphifyPipeline(", b"run_graphify_extract(tmp_corpus)\n        pipeline = LiveGraphifyPipeline(")
    edited = {**other, CLIENT: change}
    yield "cross-file", edited
    # Remove one provider and redirect its caller to the surviving alternative.
    node, = [n for n in ast.parse(files[PROVIDER]).body
             if isinstance(n, ast.FunctionDef) and n.name == "run_graphify_update"]
    lines = files[PROVIDER].splitlines(keepends=True)
    del lines[node.lineno-1:node.end_lineno]
    after = b"".join(lines).replace(b"run_graphify_update(", b"run_graphify_extract(")
    yield "delete", {**edited, PROVIDER: after}
    yield "restore", files
    yield "syntax", {**files, CLIENT: files[CLIENT] + b"\ndef broken(:\n"}


def ok(response, code=200):
    assert response.status_code == code, (response.request.url, response.status_code, response.text[:1000])
    return response.json()


def operation(api, work, prefix, label, day):
    started = monotonic()
    body = {"kind": "index" if label == "index" else "refresh", "valid_time": f"2026-12-{day:02}T00:00:00Z"}
    item = ok(api.post(prefix + "/operations", json=body), 202)
    while monotonic() - started < 145:
        result = ok(api.get(prefix + "/operations/" + item["id"]))
        if result["state"] not in ("queued", "running"):
            elapsed = (monotonic() - started) * 1000
            save(work / f"{label}-operation.json", {"request": body, "response": result, "poll_wall_ms": elapsed})
            if label == "syntax":
                assert result["state"] == "failed" and re.search(r"syntax|invalid python|parse", result["error"], re.I), result["error"]
            else:
                assert result["state"] == "succeeded", result.get("error")
            return elapsed
        sleep(.1)
    raise TimeoutError(label)


def transition(api, work, engine, prefix, label, day):
    from ri import derived_engine, full_comparator
    before = engine.derived_beliefs
    target_calls, full_calls, reports = [], [], []
    target, full, evaluate = derived_engine.evaluate_rule, full_comparator.evaluate_rule, engine.evaluate_derived

    def instrument(func, calls):
        def count(spec, *args, **kwargs):
            if spec.belief_id in before:
                calls.append(spec.belief_id)
            return func(spec, *args, **kwargs)
        return count

    def capture(*args, **kwargs):
        result = evaluate(*args, **kwargs)
        reports.append(result)
        return result

    with patch.object(derived_engine, "evaluate_rule", instrument(target, target_calls)), \
            patch.object(full_comparator, "evaluate_rule", instrument(full, full_calls)), \
            patch.object(engine, "evaluate_derived", capture):
        elapsed = operation(api, work, prefix, label, day)
    report, = reports
    m = report.metrics
    assert sorted(full_calls) == sorted(before) and sorted(target_calls) == sorted(m.selected_existing_ids)
    assert len(full_calls) == m.evals_existing_full and len(target_calls) == m.evals_existing_targeted
    assert not engine.is_pending
    def state(row):
        return (row.research_state, row.storage_status, sorted(row.active_supports), row.conflict_flag, row.version)
    missed = [k for k in before if state(report.derived_states[k]) != state(report.comparator_states[k])]
    affected = {k for k in before if state(before[k]) != state(report.comparator_states[k])}
    row = {"metrics": m.to_dict(), "full_calls": full_calls, "targeted_calls": target_calls,
           "mismatches": missed, "reference_affected": sorted(affected), "poll_wall_ms": elapsed,
           "new_ids": sorted(m.newly_derived_ids), "alternative": state(report.derived_states[RULE])}
    save(work / f"{label}-evaluation.json", row)
    assert not missed and affected == m.reference_affected_ids and not affected.difference(target_calls)
    if label in ("no-op", "unrelated"):
        assert not target_calls
    return {"targeted": len(target_calls), "full": len(full_calls), "changed": len(affected),
            "new": m.newly_derived_count, "poll_wall_ms": elapsed, "alternative": row["alternative"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="Functional checks only. Do not benchmark latency.")
    args = parser.parse_args()
    work = prepare("e2", smoke=args.smoke)
    from fastapi.testclient import TestClient
    from ri.product import create_product_app
    from ri.live_pipeline import compute_corpus_identity
    origin = work / "origin"
    files = checkout(origin)
    save(work / "corpus.json", {"revision": REVISION, "sources": inventory(files)})
    results, scores = {}, {}
    with TestClient(create_product_app(), base_url="http://127.0.0.1") as api:
        project = ok(api.post("/api/projects", json={"name": "E2 legacy RI", "path": str(origin)}), 201)
        prefix = "/api/projects/" + project["id"]
        scope = prefix + "/workspace/api"
        history = scope + "/beliefs/" + quote(RULE, safe="")
        operation(api, work, prefix, "index", 20)
        state = api.app.state.projects.get_app(project["id"]).state
        engine = state.derived_engine
        binding = state.ledger.get_binding()
        assert binding.extractor_version == "0.9.133"
        save(work / "binding.json", binding.to_dict())
        identity = compute_corpus_identity(binding.corpus_root)
        assert identity["snapshot_hash"] == binding.last_snapshot_hash
        save(work / "indexed.json", identity)
        baseline = ok(api.get(scope + "/assertions"))
        save(work / "baseline.json", baseline)
        scores["index"] = structural(baseline, key(files))
        providers = scores["index"]["actual_definitions"]
        assert set(providers) == NAMES
        supports = {name: next(r["evidence_id"] for r in baseline if r["subject_id"] == node
                              and r["source_file"] == PROVIDER and r["predicate"] == "exists")
                    for name, node in providers.items()}
        ok(api.post(scope + "/derived/register", json={"belief_id": RULE, "rule_id": "R2_ALTERNATIVE_SUPPORT",
                                                       "evidence_ids": sorted(supports.values())}))
        for day, (label, current) in enumerate(mutations(files), 21):
            for name, data in current.items():
                if (origin / name).read_bytes() != data:
                    (origin / name).write_bytes(data)
            if label == "syntax":
                try:
                    key(current)
                except SyntaxError as err:
                    save(work / "syntax-expected.json", {"file": err.filename, "line": err.lineno})
                else:
                    raise AssertionError("Syntax intervention was ineffective")
                before = state.ledger.get_binding()
                operation(api, work, prefix, label, day)
                after = state.ledger.get_binding()
                assert before is not None and before == after
                save(work / "syntax-rollback.json", {"sequence": after.snapshot_sequence, "hash": after.last_snapshot_hash})
                assert ordered(ok(api.get(scope + "/assertions"))) == ordered(restored)
                (origin / CLIENT).write_bytes(files[CLIENT])
                break
            reference = key(current)
            save(work / f"{label}-input.json", {"sources": inventory(current),
                                                "calls": sorted(reference[1]), "definitions": sorted(reference[0])})
            row = transition(api, work, engine, prefix, label, day)
            current_binding = state.ledger.get_binding()
            assert current_binding.identity_tuple() == binding.identity_tuple()
            save(work / f"{label}-binding.json", current_binding.to_dict())
            results[label] = row
            print(label, row, flush=True)
            rows = ok(api.get(scope + "/assertions"))
            if label == "restore":
                assert binding.last_snapshot_hash == current_binding.last_snapshot_hash
            scores[label] = structural(rows, reference)
            save(work / f"{label}-structural.json", scores[label])
            expected_support = sorted(supports[name] for name in reference[0])
            assert row["alternative"][:4] == ("SUPPORTED_VALID", "CURRENT", expected_support, False)
            if label == "restore":
                restored = rows
                assert ordered(rows) == ordered(baseline)
        versions = sorted(ok(api.get(history))["history"], key=lambda r: r["system_from"])
        assert [v["status"] for v in versions] == ["CURRENT", "STALE", "CURRENT", "STALE", "CURRENT"]
        assert all(a["system_to"] == b["system_from"] for a, b in zip(versions, versions[1:]))
        assert versions[-1]["system_to"] is None
        save(work / "history.json", versions)
    with TestClient(create_product_app(), base_url="http://127.0.0.1") as api:
        assert sorted(ok(api.get(history))["history"], key=lambda r: r["system_from"]) == versions
        assert ordered(ok(api.get(scope + "/assertions"))) == ordered(restored)
    save(work / "summary.json", {"experiment": "E2", "smoke_only": args.smoke, "revision": REVISION, "results": results,
                                 "syntax_abort": True, "reopened": True, "structure": scores})
    print("E2 complete. Structural errors by step:",
          {k: len(v["false_positive"]) + len(v["false_negative"]) for k, v in scores.items()})


if __name__ == "__main__":
    main()





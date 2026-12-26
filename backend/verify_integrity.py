"""Recheck protected sources and Git against the RI-009A start snapshot."""
import hashlib
import json
from pathlib import Path
import runpy

BACKEND = Path(__file__).resolve().parent
ROOT = BACKEND.parents[2]
REPORTS = BACKEND / "reports"


def changes(before, after):
    result = {}
    for kind, initial in before.items():
        current = after[kind]
        missing = sorted(initial.keys() - current.keys())
        added = sorted(current.keys() - initial.keys())
        content = []
        metadata = []
        for name in sorted(initial.keys() & current.keys()):
            old, new = initial[name], current[name]
            if isinstance(old, dict) and (old["sha256"], old["bytes"]) != (new["sha256"], new["bytes"]):
                content.append({"path": name, "before": old, "after": new})
            elif old != new:
                metadata.append({"path": name, "before": old, "after": new})
        result[kind] = {"count": len(current), "removed": missing, "added": added,
                        "content_changed": content, "metadata_changed": metadata}
    return result


def main():
    approved_inspection = runpy.run_path(str(ROOT / "workspace/lane-a/prepare.py"))
    initial = json.loads((REPORTS / "integrity-before.json").read_bytes())
    report = {"inventories": {}, "changes": []}
    for group in ("original", "lane-b/environment/.venv", "lane-b/graphify-0.9.129"):
        target = ROOT if group == "original" else ROOT / "workspace" / group
        exclusions = approved_inspection["CONTROL"] if group == "original" else ()
        observed = approved_inspection["inventory"](target, exclusions)
        delta = changes(initial[group], observed)
        report["inventories"][group] = delta
        for kind, items in delta.items():
            for name, values in items.items():
                if name != "count" and values:
                    report["changes"].append({"scope": group, "kind": kind, "type": name, "items": values})
    report["git"] = {"before": initial["git"], "after": approved_inspection["git_state"]()}
    report["capsule"] = {"before": initial["capsule"], "after": approved_inspection["verify_capsule"]()}
    expectations = json.loads((REPORTS / "input-verification.json").read_bytes())["hashes"]
    input_failures = []
    for path, digest in expectations.items():
        base = ROOT / "workspace" if path.startswith("lane-b/") else ROOT / "workspace/lane-a"
        target = base / path
        with target.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        expected = digest.get("sha256") if isinstance(digest, dict) else digest
        if actual != expected:
            input_failures.append({"path": path, "before": expected, "after": actual})
    report["verified_frozen_inputs"] = len(expectations) - len(input_failures)
    report["input_content_changes"] = input_failures
    report["documented_exclusions"] = {
        "original_inventory": ["workspace/ (concurrent frontend and isolated lanes)", ".pytest_cache/", "graphify/.pytest_cache/"],
        "checked_separately": ["c7 and r1 frozen inputs", "Lane B Graphify and virtual environment",
                               "capsule outer SHA-256", "Git HEAD, index content and porcelain"],
    }
    clean = (not report["changes"] and not input_failures and report["git"]["before"] == report["git"]["after"]
             and report["capsule"]["before"] == report["capsule"]["after"])
    report["status"] = "PASS" if clean else "FAIL"
    (REPORTS / "integrity-final.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "changed_groups": report["changes"],
                      "input_content_changes": input_failures}, indent=2))
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Capture real response examples and reproduce the two-file assertion count."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import shutil
from urllib.parse import quote

from fastapi.testclient import TestClient

from ri.adapter import GraphifyAdapter
from ri.app import create_app
from ri.live_pipeline import canonical_extraction_config, resolve_graphify_runtime, run_graphify_extract

BASE = Path(__file__).resolve().parent
RUN = BASE / "runtime" / "product-evidence"
LANE_A = BASE.parents[1] / "lane-a"
REPORTS = BASE / "reports"
FILES = ("sample.py", "sample2.py")


def emit(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def copy_corpus(origin, destination):
    destination.mkdir(parents=True, exist_ok=False)
    items = {}
    for name in FILES:
        data = (origin / name).read_bytes()
        (destination / name).write_bytes(data)
        items[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return items


def comparison(run):
    comparisons = {}
    for lane in ("r1", "c7"):
        origin = LANE_A / lane / "graphify-runtime-recon" / "corpus"
        target = run / lane
        manifest = copy_corpus(origin, target)
        graph, graph_manifest = run_graphify_extract(target, force=True)
        graph_assertions = GraphifyAdapter(graph, graph_manifest).load()
        comparisons[lane] = {
            "source": str(origin.relative_to(BASE.parents[2])),
            "source_manifest": manifest,
            "graph_path": graph.relative_to(BASE).as_posix(),
            "manifest_path": graph_manifest.relative_to(BASE).as_posix(),
            "count": len(graph_assertions),
            "map": {a.evidence_id: asdict(a) for a in graph_assertions},
        }
    legacy_graph = BASE / "graphify-runtime-recon/output/graphify-out/graph.json"
    legacy_manifest = legacy_graph.with_name("manifest.json")
    legacy = GraphifyAdapter(legacy_graph, legacy_manifest, require_raw=False).load()
    legacy_map = {a.evidence_id: asdict(a) for a in legacy}
    current_map = comparisons["r1"]["map"]
    def semantic(records):
        return {(a["source_file"], a["subject_id"], a["predicate"], a["object_id"]): a["evidence_id"]
                for a in records.values()}
    old, new = semantic(legacy_map), semantic(current_map)
    result = {
        "runtime": resolve_graphify_runtime(), "configuration": canonical_extraction_config(),
        "reproductions": comparisons,
        "same_source_bytes": comparisons["c7"]["source_manifest"] == comparisons["r1"]["source_manifest"],
        "same_complete_assertion_map": comparisons["c7"]["map"] == current_map,
        "historical_alternate": {"artifact": legacy_graph.relative_to(BASE).as_posix(),
                                 "sha256": hashlib.sha256(legacy_graph.read_bytes()).hexdigest(),
                                 "count": len(legacy_map), "map": legacy_map},
        "current_only_semantic_claims": [current_map[new[key]] for key in sorted(new.keys() - old.keys())],
        "archived_only_semantic_claims": [legacy_map[old[key]] for key in sorted(old.keys() - new.keys())],
        "shared_semantic_claims": len(old.keys() & new.keys()),
        "original_22_run_source_hashes_and_command": "Unavailable in the inspected handoff materials",
    }
    emit(REPORTS / "assertion-count-comparison.json", result)
    print("Two-file counts:", comparisons["r1"]["count"], comparisons["c7"]["count"], len(legacy_map))


def capture_api(run):
    corpus = run / "api-corpus"
    copy_corpus(BASE / "graphify-runtime-recon/corpus", corpus)
    db = run / "api-ledger.db"
    app = create_app(db, corpus)
    emit(REPORTS / "openapi.json", app.openapi())
    examples = {}

    def record(name, response, expected=200):
        assert response.status_code == expected, (name, response.status_code, response.text)
        examples[name] = {"status": response.status_code, "body": response.json()}
        return response.json()

    with TestClient(app) as api:
        record("fresh_status", api.get("/api/status"))
        bootstrap = record("bootstrap", api.post("/api/bootstrap"))
        record("status", api.get("/api/status"))
        record("assertions", api.get("/api/assertions", params={"source_file": "sample.py"}))
        beliefs = record("beliefs", api.get("/api/beliefs"))
        record("belief_detail", api.get("/api/beliefs/" + quote(beliefs[0]["belief_id"], safe="")))
        record("dependencies", api.get("/api/dependencies"))
        record("system_history", api.get("/api/history/system", params={"as_of": bootstrap["system_time"]}))
        record("valid_history_unknown", api.get("/api/history/valid", params={"as_of": bootstrap["system_time"]}))
        derived = record("derived", api.get("/api/derived"))
        assert derived
        record("derived_detail", api.get("/api/derived/" + quote(derived[0]["belief_id"], safe="")))
        presentation = record("presentation", api.post("/api/presentation"))
        html = api.get(presentation["html"])
        assert html.status_code == 200
        examples["presentation_download"] = {
            "status": html.status_code, "headers": {key: html.headers[key] for key in
                                                   ("content-type", "content-disposition", "x-content-type-options")},
            "bytes": len(html.content), "external_links": sorted(set(re.findall(r'https://[^"<> ]+', html.text)))[:30],
        }
        sample = corpus / "sample.py"
        original = sample.read_text(encoding="utf-8")
        removed = next(line for line in original.splitlines(keepends=True) if ".available(" in line)
        sample.write_text(original.replace(removed, "        return False\n", 1), encoding="utf-8")
        reconciliation = record("targeted_and_full_comparison", api.post("/api/reconcile", json={"changed_file": "sample.py"}))
        assert reconciliation["derived"]["metrics"]["targeted_vs_full_parity"]
        record("derived_metrics", api.get("/api/derived-metrics"))
    restarted = create_app(db, corpus)
    with TestClient(restarted) as api:
        record("restarted_status", api.get("/api/status"))
    emit(REPORTS / "api-examples.json", examples)


if __name__ == "__main__":
    RUN.mkdir(parents=True, exist_ok=True)
    run = RUN / str(len(list(RUN.iterdir())))
    run.mkdir()
    comparison(run)
    capture_api(run)

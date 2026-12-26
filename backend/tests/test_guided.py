from hashlib import sha256
from tests.test_project_workspace import _fixture, _client, _project, _ok, _wait, _operation
from tests.test_project_answers import _ask


def test_scoped_guide_import_and_memory(tmp_path, monkeypatch):
    root = _fixture(tmp_path, monkeypatch) / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg/__init__.py").write_text("")
    (root / "pkg/engine.py").write_text("def calculate(): return 2\n")
    src = root / "from_pkg.py"
    src.write_text("from pkg import engine\n\ndef twice():\n    engine.calculate()\n    engine.calculate()\n")
    with _client() as api:
        project = _project(api, root)
        base = project + "/v1/"
        assert _ok(api.get(base + "guide"))["next_step"] == "index"
        _wait(api, project, _operation(api, project, "index"))
        guide = _ok(api.get(base + "guide"))
        snap = guide["snapshot"]
        assert snap["graphify_version"] == "0.9.133"
        ref = {k:snap[k] for k in ("snapshot_hash", "snapshot_sequence")}
        assert guide["health"] == "ready" and guide["freshness"] == "current"
        raw = api.get(base + "graph", params=ref).content
        assert sha256(raw).hexdigest() == snap["graph_sha256"]
        def read(kind, **extra):
            return _ok(api.post(base+"context", json=dict(ref, kind=kind, **extra)))["data"]
        report = read("report")["markdown"]
        assert report.startswith("# Architecture Report")
        assert "graphify-presentation" not in report and "run `graphify query`" not in report
        assert read("architecture")["nodes"]
        assert read("summary")["assertions"]
        assert read("query", query={"operation":"def", "name":"twice"})["outcome"] == "ok"
        progress = _ok(api.post(base+"progress", json=dict(ref, step="report")))
        assert "report" in progress["completed"]
        rows = _ok(api.get(project+"/workspace/api/assertions"))
        imports = [r for r in rows if r["predicate"]=="imports_from"]
        assert sorted(r["object_id"] for r in imports) == ["pkg_engine", "pkg_init"]
        assert all(r["context"] == "import" for r in imports)
        imports = [r for r in imports if r["object_id"] == "pkg_engine"]
        data = read("evidence", evidence_id=imports[0]["evidence_id"])
        assert data["direct"] and data["assertion"]["source_locations"] == ["L1"]
        answer = _ask(api, project, "Who imports pkg/engine.py?")
        assert answer["outcome"] == "evidence", answer
        cite = answer["facts"][0]["citation"]
        assert (cite["path"], cite["line"], cite["excerpt"]) == ("from_pkg.py",1,"from pkg import engine")
        assert _ask(api, project, "Who imports ghost.py?")["outcome"] == "unknown"
        called = _ask(api, project, "Who calls calculate?")
        assert {f["citation"]["line"] for f in called["facts"]} == {4,5}, called
        note = dict(question="Who imports engine?", answer=cite["excerpt"],
                    source_snapshot_hash=ref["snapshot_hash"], corpus_id=snap["corpus_id"])
        assert _ok(api.post(project+"/work-memory",json=note))["memory_count"] == 1
        (root / "other").mkdir()
        (root / "other/engine.py").write_text("def other(): return 3\n")
        assert _ok(api.get(base+"guide"))["freshness"] == "changed"
        assert _ask(api,project,"Who calls calculate?")["outcome"] == "stale_snapshot"
        _wait(api, project, _operation(api,project,"refresh"))
        assert api.post(base+"context",json=dict(ref,kind="summary")).status_code == 409
        assert api.post(project+"/work-memory",json=note).status_code == 409
        assert _ask(api, project, "Who imports engine.py?")["outcome"] == "insufficient_evidence"
        assert _ask(api, project, "Who imports pkg/engine.py?")["outcome"] == "evidence"
    with _client() as api:
        assert _ok(api.get(project+"/work-memory"))["records"][0]["historical"]
        guide = _ok(api.get(base+"guide"))
        assert {"report","refresh"} <= set(guide["completed"])

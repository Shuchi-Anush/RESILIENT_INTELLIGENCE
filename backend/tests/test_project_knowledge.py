"""Exercise native Graphify documentation in the managed product API."""
from contextlib import closing
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from fastapi.testclient import TestClient

from ri.product import create_product_app


def _make_corpus(tmp_path, monkeypatch):
    imports = tmp_path / "source"
    corpus = imports / "library"
    corpus.mkdir(parents=True)
    data = tmp_path / "store"
    data.mkdir()
    monkeypatch.setenv("RI_PROJECTS_DIR", str(data / "projects"))
    monkeypatch.setenv("RI_IMPORT_ROOTS", str(imports))
    monkeypatch.setenv("RI_DATA_DIR", str(data))
    monkeypatch.delenv("RI_DATABASE_URL", raising=False)
    monkeypatch.delenv("RI_DATABASE_PATH", raising=False)
    monkeypatch.delenv("RI_CODEBASE_PATH", raising=False)
    monkeypatch.delenv("RI_REDIS_URL", raising=False)
    return corpus


def test_native_wiki_and_report_browsing(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path, monkeypatch)
    (corpus / "pipeline.py").write_text(
        "def extract(source):\n    return source.strip()\n\n"
        "def normalize(value):\n    return extract(value).lower()\n", encoding="utf8")
    (corpus / "driver.py").write_text(
        "from pipeline import normalize\n\n"
        "def launch(value):\n    return normalize(value)\n", encoding="utf8")
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        imported = client.post("/api/projects", json={"path": str(corpus)})
        assert imported.status_code == 201, imported.text
        project = imported.json()["id"]
        route = f"/api/projects/{project}"
        assert client.get(f"{route}/wiki").status_code == 409
        store = app.state.projects
        job = client.post(f"{route}/operations", json={"kind": "index"})
        assert job.status_code == 202, job.text
        # A barrier after the managed indexing task avoids profiling races and
        # exercises the same real worker and native export as the product UI.
        store.worker.submit(lambda: None).result(timeout=90)
        operation = client.get(f"{route}/operations/{job.json()['id']}")
        assert operation.json()["state"] == "succeeded", operation.text

        missing = client.get(f"{route}/wiki")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "export_unavailable"
        artifact = client.post(f"{route}/wiki")
        assert artifact.status_code == 200, artifact.text
        receipt = artifact.json()
        assert receipt["format"] == "wiki" and receipt["snapshot"]["representation"] == "clustered"
        assert receipt == client.post(f"{route}/wiki").json()

        index = client.get(f"{route}/wiki", params={"limit": 1})
        assert index.status_code == 200 and index.json()["pages"][0]["path"] == "index.md", index.text
        assert index.json()["snapshot"] == receipt["snapshot"] and index.json()["artifact_sha256"] == receipt["sha256"]
        assert index.json()["total"] >= 2
        next_page = client.get(f"{route}/wiki", params={"offset": 1, "limit": 1})
        assert next_page.json()["pages"][0]["path"] != "index.md"
        search = client.get(f"{route}/wiki", params={"q": "KNOWLEDGE GRAPH INDEX"})
        assert search.status_code == 200 and search.json()["total"] == 1
        assert search.json()["pages"][0]["path"] == "index.md"
        assert client.get(f"{route}/wiki", params={"q": "term that isn't present"}).json()["total"] == 0
        page = client.get(f"{route}/wiki/page", params={"path": "index.md", "limit": 2})
        assert page.status_code == 200 and "# Knowledge Graph Index" in page.json()["markdown"], page.text
        assert page.json()["next_line"] == 3 and page.json()["end_line"] == 2
        assert page.json()["content_sha256"] != receipt["sha256"]
        assert client.get(f"{route}/wiki/page", params={"path": "../index.md"}).status_code == 422
        assert client.get(f"{route}/wiki/page", params={"path": "missing.md"}).status_code == 404
        assert client.get(f"{route}/wiki/page", params={"path": "index.md", "line": 9999}).status_code == 416

        report = client.get(f"{route}/architecture-document", params={"limit": 4})
        assert report.status_code == 200, report.text
        assert report.json()["snapshot"] == receipt["snapshot"]
        assert report.json()["path"] == "GRAPH_REPORT.md" and report.json()["total_lines"] > 4
        assert "Report" in report.json()["markdown"]
        (store.corpus(project) / "pipeline.py").write_text("def changed(): return 9\n", encoding="utf8")
        for endpoint in ("wiki", "wiki/page?path=index.md", "architecture-document"):
            stale = client.get(f"{route}/{endpoint}")
            assert stale.status_code == 409 and stale.json()["detail"]["code"] == "source_changed"


def test_native_wiki_preserves_incoming_edge_direction(tmp_path, monkeypatch):
    from zipfile import ZipFile

    corpus = _make_corpus(tmp_path, monkeypatch)
    (corpus / "core.py").write_text(
        "def target():\n    return 1\n", encoding="utf8",
    )
    (corpus / "hub_caller.py").write_text(
        "from core import target\n\n"
        "def call_a():\n    return target()\n\n"
        "def call_b():\n    return target()\n",
        encoding="utf8",
    )
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        project = client.post("/api/projects", json={"path": str(corpus)}).json()["id"]
        route = f"/api/projects/{project}"
        job = client.post(f"{route}/operations", json={"kind": "index"})
        assert job.status_code == 202
        app.state.projects.worker.submit(lambda: None).result(timeout=90)
        assert client.post(f"{route}/wiki").status_code == 200
        pages = client.get(f"{route}/wiki", params={"limit": 50}).json()["pages"]
        target_pages = [
            client.get(f"{route}/wiki/page", params={"path": p["path"], "limit": 100}).json()
            for p in pages
            if "target" in p["path"].lower()
        ]
        god_page = next((pg for pg in target_pages if "## Connections" in pg["markdown"]), None)
        assert god_page is not None, f"Expected god-node article for target() in {pages}"
        assert "_(incoming)_" in god_page["markdown"], god_page["markdown"]


def test_native_infrastructure_preview_does_not_touch_the_ledger(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path, monkeypatch)
    sql = b"CREATE TABLE orders (id INTEGER);\nCREATE VIEW orders_view AS SELECT id FROM orders;\n"
    terraform = b'''variable "region" { default = "local" }
resource "local_file" "example" { content = var.region }
output "region" { value = var.region }
'''
    for name, content in (("schema.sql", sql), ("main.tf", terraform)):
        (corpus / name).write_bytes(content)
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        imported = client.post("/api/projects", json={"path": str(corpus)})
        assert imported.status_code == 201, imported.text
        project = imported.json()["id"]
        source = app.state.projects.corpus(project)
        route = f"/api/projects/{project}/native-preview"
        readiness = client.get(f"{route}/capabilities").json()
        for name, language, grammar, relation, content in (
            ("schema.sql", "sql", "tree_sitter_sql", "reads_from", sql),
            ("main.tf", "terraform", "tree_sitter_hcl", "references", terraform),
        ):
            available = find_spec(grammar) is not None
            assert readiness[language] is available
            reply = client.get(route, params={"path": name})
            if not available:
                assert reply.status_code == 501, reply.text
                continue
            assert reply.status_code == 200, reply.text
            result = reply.json()
            assert result["representation"] == "native_file_preview" and result["language"] == language
            assert result["source_path"] == name and result["source_sha256"] == sha256(content).hexdigest()
            assert len(result["nodes"]) >= 3
            assert any(edge["relation"] == relation and edge["source_location"].startswith("L") for edge in result["edges"])
            assert all(edge["source_file"] == name for edge in result["edges"])
        assert not (source.parent / "ledger.db").exists()
        assert not (source / "graphify-out").exists()
        assert client.get(f"/api/projects/{project}").json()["indexed"] is False


def test_native_tree_and_callflow_preserve_direction_and_staleness(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path, monkeypatch)
    (corpus / "pkg").mkdir()
    (corpus / "pkg" / "engine.py").write_text(
        "def compute_score(x):\n    return x + 1\n", encoding="utf8",
    )
    (corpus / "api.py").write_text(
        "from pkg.engine import compute_score\n\n"
        "def handle_request():\n    return compute_score(10)\n",
        encoding="utf8",
    )
    for file, class_name in (("one.py", "First"), ("two.py", "Second")):
        (corpus / file).write_text(
            f"def duplicate():\n    return 1\n\ndef visit_{class_name}():\n    return duplicate()\n\n"
            f"class {class_name}:\n    def __init__(self):\n        pass\n"
            "    def __post_init__(self):\n        pass\n\n"
            f"class Another{class_name}:\n    def __init__(self):\n        pass\n"
            "    def __post_init__(self):\n        pass\n", encoding="utf8",
        )
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        store = app.state.projects
        project = client.post("/api/projects", json={"path": str(corpus)}).json()["id"]
        route = f"/api/projects/{project}"
        assert client.post(f"{route}/operations", json={"kind": "index"}).status_code == 202
        store.worker.submit(lambda: None).result(timeout=90)

        tree = client.get(f"{route}/tree")
        assert tree.status_code == 200, tree.text
        tree_body = tree.json()
        assert tree_body["total_nodes"] > 0 and tree_body["root"]["children"]
        assert any("compute_score" in key for key in tree_body["symbol_locations"])
        stack = [tree_body["root"]]
        symbols = []
        while stack:
            leaf = stack.pop()
            if leaf["symbol"]:
                symbols.append(leaf["symbol"])
            stack.extend(leaf["children"])
        graph_file = store.corpus(project) / "graphify-out" / "graph.json"
        raw = graph_file.read_bytes()
        source_snapshot = tree_body["snapshot"]["snapshot_hash"]
        raw_nodes = {node["id"]: node for node in json.loads(raw)["nodes"]}
        expected = {"L1", "L8", "L10", "L14", "L16"}
        for file, class_name in (("one.py", "First"), ("two.py", "Second")):
            matching = [symbol for symbol in symbols if symbol["source_file"] == file]
            assert expected <= {symbol["source_location"] for symbol in matching}
            assert len({symbol["id"] for symbol in matching}) == len(matching)
            for symbol in matching:
                if symbol["source_location"] not in expected:
                    continue
                raw_node = raw_nodes[symbol["id"]]
                assert raw_node["source_file"] == file and raw_node["source_location"] == symbol["source_location"]
                selector = f"tree-node:{source_snapshot}:{symbol['id']}"
                operations = ("def", "callers", "affected") if symbol["source_location"] == "L1" else ("def",)
                for operation in operations:
                    result = client.post(f"{route}/workspace/api/graphify/query", json={"operation": operation, "name": selector})
                    assert result.status_code == 200, result.text
                    answer = result.json()
                    assert answer["outcome"] == "ok", answer
                    if operation == "def":
                        assert f"{file}:{symbol['source_location'][1:]}" in answer["text"]
                    else:
                        assert f"visit_{class_name}" in answer["text"], answer
        assert graph_file.read_bytes() == raw
        stale = client.post(f"{route}/workspace/api/graphify/query", json={"operation": "def", "name": "tree-node:old:id"})
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "tree_snapshot_changed"

        cf = client.get(f"{route}/callflow")
        assert cf.status_code == 200, cf.text
        cf_body = cf.json()
        assert cf_body["total_nodes"] > 0 and cf_body["sections"]
        assert all(not sec["name"].startswith("Community ") for sec in cf_body["sections"])
        rows = [row for sec in cf_body["sections"] for row in sec["call_rows"]]
        score_row = next((r for r in rows if "compute_score" in r["label"]), None)
        assert score_row is not None and any("handle_request" in c or "api.py" in c for c in score_row["callers"]), rows

        (store.corpus(project) / "api.py").write_text("def handle_request(): return 0\n", encoding="utf8")
        assert client.get(f"{route}/tree").status_code == 409
        assert client.get(f"{route}/callflow").status_code == 409


def test_mutual_calls_preserve_both_structured_diagram_directions(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path, monkeypatch)
    (corpus / "walk.py").write_text(
        "def visit(node):\n    for child in node.children:\n        expand(child)\n\n"
        "def expand(node):\n    visit(node)\n", encoding="utf8",
    )
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        store = app.state.projects
        project = client.post("/api/projects", json={"path": str(corpus)}).json()["id"]
        route = f"/api/projects/{project}"
        assert client.post(f"{route}/operations", json={"kind": "index"}).status_code == 202
        store.worker.submit(lambda: None).result(timeout=90)
        root = store.corpus(project)
        raw_path = root / "graphify-out/graph.json"
        clustered_path = root / "graphify-presentation/graphify-out/graph.json"
        raw_bytes, clustered_bytes = raw_path.read_bytes(), clustered_path.read_bytes()
        clustered = json.loads(clustered_bytes)
        assert clustered["directed"] is False
        assert any(edge.get("reverse_call") for edge in clustered["links"])
        flow = client.get(f"{route}/callflow")
        assert flow.status_code == 200, flow.text
        rows = [edge for section in flow.json()["sections"] for edge in section["diagram_edges"]
                if edge["relation"] == "calls"]
        ids = {n["label"].removesuffix("()"): n["id"] for n in json.loads(raw_bytes)["nodes"]}
        expected = {(ids["visit"], ids["expand"]), (ids["expand"], ids["visit"])}
        assert expected <= {(edge["source"], edge["target"]) for edge in rows}
        recovered, = (edge for edge in rows if edge["confidence"] == "UNSPECIFIED")
        assert recovered["weight"] == 0.0
        assert raw_path.read_bytes() == raw_bytes and clustered_path.read_bytes() == clustered_bytes


def test_extended_native_previews_and_isolated_work_memory(tmp_path, monkeypatch):
    corpus = _make_corpus(tmp_path, monkeypatch)
    (corpus / "app.py").write_text("def process_order():\n    return 1\n", encoding="utf8")
    (corpus / "pyproject.toml").write_text(
        '[project]\nname = "order-svc"\nversion = "0.1.0"\ndependencies = ["fastapi"]\n',
        encoding="utf8",
    )
    (corpus / ".mcp.json").write_text(
        '{"mcpServers":{"ri":{"command":"python","args":["-m","graphify.serve"]}}}',
        encoding="utf8",
    )
    (corpus / "index.scip.json").write_text(
        '{"documents":[{"relative_path":"app.py","language":"python","symbols":[{"symbol":"scip pkg app/process_order().","kind":"Function","display_name":"process_order","occurrences":[{"range":[1,4,17]}]}]}]}',
        encoding="utf8",
    )
    has_pypdf = find_spec("pypdf") is not None
    if has_pypdf:
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        with (corpus / "spec.pdf").open("wb") as fh:
            writer.write(fh)

    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        store = app.state.projects
        project = client.post("/api/projects", json={"path": str(corpus)}).json()["id"]
        route = f"/api/projects/{project}"
        assert client.post(f"{route}/operations", json={"kind": "index"}).status_code == 202
        store.worker.submit(lambda: None).result(timeout=90)
        before_assertions = client.get(f"{route}/workspace/api/assertions").json()

        caps = client.get(f"{route}/native-preview/capabilities").json()
        assert caps["manifest"] is True and caps["mcp_config"] is True and caps["scip"] is True
        assert caps["pdf"] is has_pypdf

        man = client.get(f"{route}/native-preview", params={"path": "pyproject.toml"})
        assert man.status_code == 200 and man.json()["language"] == "manifest"
        assert any(n["label"] == "order-svc" for n in man.json()["nodes"])

        mcp_prev = client.get(f"{route}/native-preview", params={"path": ".mcp.json"})
        assert mcp_prev.status_code == 200 and mcp_prev.json()["language"] == "mcp_config"
        assert len(mcp_prev.json()["nodes"]) >= 2

        scip_prev = client.get(f"{route}/native-preview", params={"path": "index.scip.json"})
        assert scip_prev.status_code == 200 and scip_prev.json()["language"] == "scip"
        assert any(n["label"] == "process_order" for n in scip_prev.json()["nodes"])

        if has_pypdf:
            pdf_caps_only = corpus / "spec.pdf"
            assert not (store.corpus(project) / "spec.pdf").exists()
            # Direct confined PDF plain-text extraction remains natively available via native_preview / extract_pdf_text
            from graphify.detect import extract_pdf_text
            assert isinstance(extract_pdf_text(pdf_caps_only), str)

        empty_mem = client.get(f"{route}/work-memory")
        assert empty_mem.status_code == 200 and empty_mem.json()["memory_count"] == 0

        bad_corr = client.post(f"{route}/work-memory", json={
            "question": "What does process_order return?",
            "answer": "Returns 2",
            "outcome": "corrected",
        })
        assert bad_corr.status_code == 422

        for q_text in ("Where is process_order defined?", "What does process_order return?"):
            saved = client.post(f"{route}/work-memory", json={
                "question": q_text,
                "answer": "Defined in app.py:L1 and returns 1.",
                "source_nodes": ["process_order()"],
                "outcome": "useful",
            })
            assert saved.status_code == 200, saved.text

        mem = client.get(f"{route}/work-memory").json()
        assert mem["memory_count"] == 2
        assert len(mem["preferred"]) == 1
        assert "LESSONS" in mem["lessons_markdown"] or "Preferred" in mem["lessons_markdown"]
        assert client.get(f"{route}/workspace/api/assertions").json() == before_assertions
        assert not any(store.changes(project).values())


def test_work_memory_survives_refresh_failure_and_restart_without_entering_ledger(tmp_path, monkeypatch):
    from graphify.ingest import save_query_result

    source = _make_corpus(tmp_path, monkeypatch)
    base = "def supply():\n    return 1\n\ndef consume():\n    return supply()\n"
    (source / "main.py").write_text(base, encoding="utf8")
    other = source.parent / "other"
    other.mkdir()
    (other / "main.py").write_text(base, encoding="utf8")
    app = create_product_app()

    def operate(client, route, kind, state="succeeded"):
        result = client.post(f"{route}/operations", json={"kind": kind})
        assert result.status_code == 202, result.text
        client.app.state.projects.worker.submit(lambda: None).result(timeout=90)
        result = client.get(f"{route}/operations/{result.json()['id']}").json()
        assert result["state"] == state, result

    def ledger():
        tables = ("assertions", "beliefs", "derived_beliefs", "derived_pending", "ledger_binding", "ri_engine_state")
        with closing(sqlite3.connect(f"{(managed.parent / 'ledger.db').as_uri()}?mode=ro", uri=True)) as conn:
            return {name: sorted(conn.execute(f"SELECT * FROM {name}").fetchall(), key=repr) for name in tables}

    with TestClient(app, base_url="http://127.0.0.1") as client:
        store = app.state.projects
        project = client.post("/api/projects", json={"path": str(source)}).json()["id"]
        route = f"/api/projects/{project}"
        operate(client, route, "index")
        managed = store.corpus(project)
        initial = ledger()
        marker = "ri018b_unsupported_memory_marker"
        legacy = save_query_result("Legacy question?", marker, managed / "graphify-presentation/graphify-out/memory")
        legacy_bytes = legacy.read_bytes()
        empty = client.get(f"{route}/work-memory").json()
        assert empty["memory_count"] == 1 and empty["records"][0]["historical"]
        payload = {"question": "What does supply return?", "answer": marker,
                   "source_nodes": ["supply()"], "outcome": "corrected", "correction": "Use the definition.",
                   "source_snapshot_hash": empty["snapshot"]["snapshot_hash"], "corpus_id": empty["snapshot"]["corpus_id"]}
        saved = client.post(f"{route}/work-memory", json=payload)
        assert saved.status_code == 200, saved.text
        memory = saved.json()
        note = next(record for record in memory["records"] if not record["historical"])
        saved_path = managed.parent / "work-memory" / note["path"]
        if os.name == "nt":
            saved_path = Path("\\\\?\\" + str(saved_path))
        assert marker in saved_path.read_text(encoding="utf8") and memory["lessons_markdown"]
        assert ledger() == initial

        (source / "main.py").write_text(base + "\ndef unrelated():\n    return 8\n", encoding="utf8")
        with monkeypatch.context() as patch:
            def fail_reconcile(*args, **kwargs):
                raise RuntimeError("injected refresh failure")

            patch.setitem(store.get_app(project).state.project_operations, "reconcile", fail_reconcile)
            operate(client, route, "refresh", "failed")
        assert ledger() == initial and saved_path.is_file()
        assert client.get(f"{route}/work-memory").json()["memory_count"] == 2
        operate(client, route, "refresh")
        unrelated = client.get(f"{route}/work-memory").json()
        assert unrelated["memory_count"] == 2 and all(item["historical"] for item in unrelated["records"])
        assert unrelated["learning_overlay"] == {} and not unrelated["lessons_markdown"]
        assert client.post(f"{route}/work-memory", json=payload).status_code == 409
        (source / "main.py").write_text("def consume():\n    return 0\n", encoding="utf8")
        operate(client, route, "refresh")
        assert ledger() != initial and marker not in repr(ledger())
        assert (managed.parent / "work-memory/legacy" / legacy.name).read_bytes() == legacy_bytes
        assert saved_path.is_file() and not (managed / "graphify-out/memory").exists()

        other_project = client.post("/api/projects", json={"path": str(other)}).json()["id"]
        other_route = f"/api/projects/{other_project}"
        operate(client, other_route, "index")
        assert client.get(f"{other_route}/work-memory").json()["memory_count"] == 0
        final_state = ledger()

    with TestClient(create_product_app(), base_url="http://127.0.0.1") as client:
        after = client.get(f"{route}/work-memory").json()
        assert after["memory_count"] == 2 and all(item["historical"] for item in after["records"])
        assert after["learning_overlay"] == {} and ledger() == final_state


def test_presentation_routes_wait_briefly_for_sibling_read_lock_without_spurious_409(tmp_path, monkeypatch):
    source = _make_corpus(tmp_path, monkeypatch)
    (source / "main.py").write_text("def supply():\n    return 1\n", encoding="utf8")
    app = create_product_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        store = app.state.projects
        project = client.post("/api/projects", json={"path": str(source)}).json()["id"]
        route = f"/api/projects/{project}"
        job = client.post(f"{route}/operations", json={"kind": "index"})
        assert job.status_code == 202
        store.worker.submit(lambda: None).result(timeout=90)
        assert client.get(f"{route}/operations/{job.json()['id']}").json()["state"] == "succeeded"

        app_state = store.get_app(project).state
        locked = threading.Event()

        def hold_short_read():
            with app_state.operation_lock:
                locked.set()
                time.sleep(0.15)

        t = threading.Thread(target=hold_short_read)
        t.start()
        try:
            assert locked.wait(timeout=2.0)
            res = client.get(f"{route}/work-memory")
            assert res.status_code == 200, res.text
        finally:
            t.join(timeout=5.0)

        with monkeypatch.context() as patch:
            patch.setattr(store, "active", lambda pid: pid == project)
            busy = client.get(f"{route}/work-memory")
            assert busy.status_code == 409
            assert busy.json()["detail"]["code"] == "project_unavailable"

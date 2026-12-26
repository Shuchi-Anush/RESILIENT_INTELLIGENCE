"""Native Graphify and RI integration contracts on isolated source snapshots."""
import hashlib
from io import BytesIO
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from ri.app import create_app
from ri.graphify_product import Operation
from ri.projection_cache import ProjectionCache


@pytest.fixture(scope="module")
def product(tmp_path_factory):
    work = tmp_path_factory.mktemp("gp")
    root = work / "c"
    root.mkdir()
    (root/"core.py").write_text(
        "class Base:\n    pass\n\nclass Worker(Base):\n"
        "    def run(self):\n        return compute()\n\n"
        "def compute():\n    return 42\n", encoding="utf8")
    (root/"entry.py").write_text("from core import compute\n\ndef start():\n    return compute()\n", encoding="utf8")
    (root/"other.py").write_text("def duplicate():\n    return 2\n", encoding="utf8")
    (root/"extra.py").write_text("def duplicate():\n    return 3\n", encoding="utf8")
    (root/"test_core.py").write_text(
        "from core import compute\n\ndef test_compute():\n    assert compute() == 42\n", encoding="utf8")
    (root/"loop_a.py").write_text("from loop_b import b\n\ndef a():\n    return b()\n", encoding="utf8")
    (root/"loop_b.py").write_text("from loop_a import a\n\ndef b():\n    return a()\n", encoding="utf8")
    (root/"guide.md").write_text("# Overview\n\n## Worker lifecycle\nBound work begins here.\n", encoding="utf8")
    app = create_app(work/"ledger.db", root, projection_cache=ProjectionCache())
    with TestClient(app) as client:
        response = client.post("/api/bootstrap", json={"valid_time": "2026-10-01T00:00:00Z"})
        assert response.status_code == 200, response.text
        assert response.json()["assertion_count"] > 0
        yield client, root


def request(client, operation, **options):
    return client.post("/api/graphify/query", json={"operation": operation, **options})


@pytest.mark.parametrize(("operation", "options", "result"), [
    ("query", {"name": "compute"}, "compute"),
    ("query", {"name": "compute", "traversal": "dfs", "depth": 2}, "compute"),
    ("explain", {"name": "compute"}, "core.py"),
    ("path", {"name": "start", "target": "compute"}, "compute"),
    ("affected", {"name": "compute"}, "compute"),
    ("def", {"name": "compute"}, "core.py"),
    ("callers", {"name": "compute"}, "entry.py"),
    ("callees", {"name": "start"}, "entry.py:4  compute()"),
    ("chain", {"name": "start", "target": "compute"}, "compute"),
    ("importers", {"name": "core.py"}, "entry.py"),
    ("tests", {"name": "compute"}, "test_core.py"),
    ("outline", {"name": "core.py"}, "Worker"),
    ("god-nodes", {}, "God nodes"),
    ("cycles", {}, "loop_a.py -> loop_b.py -> loop_a.py"),
])
def test_native_structural_queries(product, operation, options, result):
    client, root = product
    response = request(client, operation, **options)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["outcome"] == "ok" and result.lower() in answer["text"].lower()
    assert answer["native_exit_code"] == 0 and not answer["truncated"]
    assert answer["snapshot"]["representation"] == "raw"
    assert answer["snapshot"]["graph_sha256"] == hashlib.sha256(
        (root/"graphify-out/graph.json").read_bytes()).hexdigest()


def test_native_refusal_and_api_validation(product):
    client, _ = product
    response = request(client, "callers", name="duplicate")
    assert response.json()["outcome"] == "ambiguous" and response.json()["native_exit_code"] == 3
    assert "other.py" in response.json()["text"] and "extra.py" in response.json()["text"]
    assert request(client, "section", name="absent heading").json()["outcome"] == "not_found"
    assert request(client, "explain", name="does_not_exist").json()["outcome"] == "not_found"
    assert request(client, "query", name="--dfs").status_code == 422
    assert request(client, "path", name="start").status_code == 422
    assert request(client, "callers", name="start", graph="../unapproved").status_code == 422
    assert client.post("/api/graphify/exports/unsupported").status_code == 422
    caps = client.get("/api/graphify/capabilities").json()
    assert caps["graphify_version"] == "0.9.133" and set(caps["operations"]) == set(Operation)


def test_native_markdown_section_is_separately_identified(product):
    client, root = product
    response = request(client, "section", name="Worker lifecycle", file="guide.md")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["outcome"] == "ok" and "Bound work begins here." in data["text"]
    assert data["document"] == {"source_file": "guide.md", "sha256": hashlib.sha256(
        (root/"guide.md").read_bytes()).hexdigest()}
    assert request(client, "section", name="Worker lifecycle", file="../guide.md").status_code == 422


def test_native_export_and_freshness(product):
    client, root = product
    graph = root/"graphify-out/graph.json"
    unmodified = graph.read_bytes()
    before = {route: client.get(route).json() for route in ("/api/assertions", "/api/beliefs", "/api/derived")}
    assert client.get("/api/graphify/architecture").status_code == 409
    old_presentation = client.post("/api/presentation")
    assert old_presentation.status_code == 200, old_presentation.text
    assert set(old_presentation.json()) == {"clustered_graph", "html", "report"}
    summary = client.get("/api/graphify/architecture").json()
    assert summary["nodes"] > 0 and summary["edges"] > 0 and summary["communities"]
    community = summary["communities"][0]
    detail = client.get("/api/graphify/architecture", params={"community": community["id"]}).json()
    assert len(detail["members"]) == community["member_count"] and community["hub_label"]

    for name, signature in {
        "tree": b"Knowledge Graph", "callflow-html": b"PK", "wiki": b"PK",
        "obsidian": b"PK", "graphml": b"<graphml", "offline-canvas": b"Canvas renderer", "cypher": b"MERGE (n:",
    }.items():
        export = client.post(f"/api/graphify/exports/{name}")
        assert export.status_code == 200, (name, export.text)
        artifact = export.json()
        assert artifact["snapshot"] == summary["snapshot"]
        download = client.get(artifact["url"])
        assert download.status_code == 200, download.text
        assert download.headers["content-disposition"].startswith("attachment")
        assert signature in download.content
        assert hashlib.sha256(download.content).hexdigest() == artifact["sha256"]
        if name in ("callflow-html", "wiki", "obsidian"):
            with ZipFile(BytesIO(download.content)) as bundle:
                names = bundle.namelist()
                assert bundle.testzip() is None
                if name == "callflow-html":
                    assert "callflow.html" in names and "flow-01.mmd" in names
                    assert b"flowchart" in bundle.read("flow-01.mmd")
                if name == "wiki":
                    assert "index.md" in names
                if name == "obsidian":
                    assert "graph.canvas" in names and any(entry.endswith(".md") for entry in names)
    assert graph.read_bytes() == unmodified
    assert all(client.get(route).json() == value for route, value in before.items())

    source = root/"entry.py"
    original = source.read_bytes()
    try:
        source.write_text("def replaced():\n    return 9\n", encoding="utf8")
        assert request(client, "def", name="compute").json()["detail"]["code"] == "source_changed"
        assert client.get("/api/graphify/exports/tree").status_code == 409
    finally:
        source.write_bytes(original)


def test_nested_source_attribution_cannot_open_unselected_file(product):
    client, root = product
    graph = root/"graphify-out/graph.json"
    original = graph.read_bytes()
    payload = json.loads(original)
    payload.get("edges", payload.get("links"))[0]["also_seen"] = [
        {"source_file": "ignored.txt", "source_location": "L1"},
    ]
    (root/"ignored.txt").write_text("This file is outside the committed code selection", encoding="utf8")
    try:
        graph.write_text(json.dumps(payload), encoding="utf8")
        response = request(client, "callers", name="compute")
        assert response.status_code == 409 and response.json()["detail"]["code"] == "graph_unusable"
    finally:
        graph.write_bytes(original)

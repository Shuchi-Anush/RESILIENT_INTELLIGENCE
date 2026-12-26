"""Focused API checks for local project source and MCP handoff."""
import asyncio
from importlib.util import find_spec
import os
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from ri.app import create_app
from ri.project_intelligence import routes
from ri.project_source import collect_source


class ProjectFixture:
    def __init__(self, path):
        self.path = path
        self.indexed = False
        self.busy = False
        self.app = None

    def get(self, project_id):
        if project_id != "mine":
            raise HTTPException(404, detail="Unknown project")
        return SimpleNamespace(indexed=self.indexed)

    def corpus(self, project_id):
        self.get(project_id)
        return self.path

    def require_current(self, project_id):
        # This fixture binds the origin directly. GraphSnapshot checks these bytes.
        assert self.corpus(project_id).is_dir()

    def active(self, project_id):
        self.get(project_id)
        return self.busy

    def get_app(self, project_id):
        self.get(project_id)
        assert self.app is not None
        return self.app


def test_project_source_inventory_and_location_preview(tmp_path):
    corpus = tmp_path / "corpus"
    origin = tmp_path / "origin"
    origin.mkdir()
    source_bytes = b"# Header\r\nvalue = 3\r\n\r\nvalue += 2\r\n"
    (origin / "fixture.py").write_bytes(source_bytes)
    (origin / "guide.md").write_text("# Quickstart\n")
    (origin / "ignored.py").write_text("raise RuntimeError()\n")
    (origin / ".graphifyignore").write_text("ignored.py\n")
    collect_source(origin, corpus)
    os.link(origin / "ignored.py", corpus / "linked.py")
    store = ProjectFixture(corpus)
    app = FastAPI()
    app.include_router(routes(store))
    with TestClient(app) as client:
        inventory = client.get("/api/projects/mine/sources", params={"limit": 1})
        assert inventory.status_code == 200, inventory.text
        assert inventory.json() == {
            "files": [{"path": "fixture.py", "bytes": len(source_bytes), "kind": "code"}],
            "total": 2, "offset": 0, "limit": 1, "view": "working_tree",
        }
        page = client.get("/api/projects/mine/sources", params={"offset": 1})
        assert [f["path"] for f in page.json()["files"]] == ["guide.md"]
        match = client.get("/api/projects/mine/sources", params={"prefix": "FIXTURE."})
        assert match.json()["total"] == 1
        preview = client.get("/api/projects/mine/source",
                             params={"path": "fixture.py", "line": 3, "before": 1, "after": 1})
        assert preview.status_code == 200, preview.text
        assert preview.json()["lines"] == [
            {"number": 2, "text": "value = 3"}, {"number": 3, "text": ""}, {"number": 4, "text": "value += 2"},
        ]
        assert preview.json()["view"] == "working_tree"
        assert len(preview.json()["sha256"]) == 64
        for path in ("ignored.py", "linked.py", "graphify-out/graph.json", "not_indexed.py"):
            assert client.get("/api/projects/mine/source", params={"path": path}).status_code == 404
        assert client.get("/api/projects/mine/source", params={"path": "fixture.py", "line": 5}).status_code == 416
        assert client.get("/api/projects/missing/sources").status_code == 404
        store.busy = True
        assert client.get("/api/projects/mine/source", params={"path": "fixture.py"}).status_code == 409


def test_project_mcp_config_requires_optional_runtime_and_fresh_graph(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    entry = corpus / "example.py"
    entry.write_text("def demo():\n    return 3\n")
    store = ProjectFixture(corpus)
    app = FastAPI()
    app.include_router(routes(store))
    store.app = create_app(db_path=tmp_path / "ledger.db", codebase_path=corpus)
    route = "/api/projects/mine/integrations"
    health_route = "/api/projects/mine/mcp/health"
    with TestClient(app) as api, TestClient(store.app) as knowledge:
        assert api.get(route).json()["mcp"]["available"] is False
        bootstrap = knowledge.post("/api/bootstrap", json={"codebase_path": str(corpus)})
        assert bootstrap.status_code == 200, bootstrap.text
        store.indexed = True
        configuration = api.get(route).json()["mcp"]
        if find_spec("mcp") is None:
            assert not configuration["available"] and "Extended" in configuration["reason"]
            assert api.post(health_route).json()["state"] == "unavailable"
            return
        assert configuration["available"] is True, configuration
        assert configuration["snapshot"]["snapshot_sequence"] == 1
        assert configuration["args"] == [
            "-I", "-B", "-m", "graphify.serve", "--graph", str(corpus / "graphify-out/graph.json"),
            "--transport", "stdio",
        ]
        assert configuration["env"]["GRAPHIFY_BACKEND"] == "none"

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def native_session():
            parameters = StdioServerParameters(**{key: configuration[key] for key in ("command", "args", "cwd", "env")})
            async with asyncio.timeout(30), stdio_client(parameters) as (read, write):
                async with ClientSession(read, write) as session:
                    initialized = await session.initialize()
                    assert initialized.server_info.name == "graphify"
                    tools = await session.list_tools()
                    assert "graph_stats" in {tool.name for tool in tools.tools}
                    stats = await session.call_tool("graph_stats", {})
                    assert not stats.is_error and "Nodes:" in stats.content[0].text

        asyncio.run(native_session())
        health = api.post(health_route)
        assert health.status_code == 200 and health.json()["state"] == "ready", health.text
        assert health.json()["snapshot"] == configuration["snapshot"]
        assert "graph_stats" in health.json()["tools"] and "Nodes:" in health.json()["graph_stats"]
        store.busy = True
        assert api.get(route).json()["mcp"]["available"] is False
        assert api.post(health_route).json()["state"] == "busy"
        store.busy = False
        entry.write_text("def demo():\n    return 4\n")
        stale = api.get(route).json()["mcp"]
        assert stale["available"] is False and stale["command"] is None
        assert api.post(health_route).json()["state"] == "stale"

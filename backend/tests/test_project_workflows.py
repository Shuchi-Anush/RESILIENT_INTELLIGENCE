"""Exercise non-authoritative cross-project merge preview and opt-in watch monitoring."""
from time import monotonic, sleep

from fastapi.testclient import TestClient

from ri.product import create_product_app


def _setup_two_repos(tmp_path, monkeypatch):
    for name in ("origins/repo_a", "origins/repo_b", "registry", "legacy", "legacy-corpus"):
        (tmp_path / name).mkdir(parents=True)
    for key, value in {
        "RI_IMPORT_ROOTS": tmp_path / "origins",
        "RI_PROJECTS_DIR": tmp_path / "registry",
        "RI_DATA_DIR": tmp_path / "legacy",
        "RI_CODEBASE_PATH": tmp_path / "legacy-corpus",
        "RI_DATABASE_PATH": tmp_path / "legacy/ledger.db",
        "RI_REDIS_ENABLED": "0",
        "GRAPHIFY_BACKEND": "none",
        "GRAPHIFY_QUERY_LOG_DISABLE": "1",
        "GRAPHIFY_OUT": "graphify-out",
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.delenv("RI_DATABASE_URL", raising=False)

    (tmp_path / "origins/repo_a/auth.py").write_text(
        "import json\n\ndef verify_token(tok: str) -> str:\n    return json.dumps({'ok': bool(tok)})\n",
        encoding="utf-8",
    )
    (tmp_path / "origins/repo_b/handler.py").write_text(
        "import json\n\ndef dispatch(payload: str) -> str:\n    return verify_token(json.loads(payload))\n",
        encoding="utf-8",
    )
    return tmp_path / "origins/repo_a", tmp_path / "origins/repo_b"


def _index(client, repo_path, name):
    proj = client.post("/api/projects", json={"path": str(repo_path), "name": name})
    assert proj.status_code == 201, proj.text
    pid = proj.json()["id"]
    op = client.post(f"/api/projects/{pid}/operations", json={"kind": "index"})
    assert op.status_code == 202, op.text
    oid = op.json()["id"]
    deadline = monotonic() + 75
    while monotonic() < deadline:
        cur = client.get(f"/api/projects/{pid}/operations/{oid}").json()
        if cur["state"] not in {"queued", "running"}:
            assert cur["state"] == "succeeded", cur
            return pid
        sleep(0.2)
    raise AssertionError("Timed out indexing fixture repo")


def test_cross_project_merge_preview_and_opt_in_watch(tmp_path, monkeypatch):
    repo_a, repo_b = _setup_two_repos(tmp_path, monkeypatch)
    with TestClient(create_product_app(), base_url="http://127.0.0.1") as client:
        id_a = _index(client, repo_a, "Auth Lib")
        id_b = _index(client, repo_b, "Edge Service")

        merge = client.post("/api/projects/merge-preview", json={"project_ids": [id_a, id_b]})
        assert merge.status_code == 200, merge.text
        doc = merge.json()
        assert doc["authoritative"] is False
        assert doc["representation"] == "exploratory_cross_repo_preview"
        assert len(doc["projects"]) == 2
        assert doc["merged_nodes"] >= 4
        assert "json" in doc["shared_external_symbols"]

        dup = client.post("/api/projects/merge-preview", json={"project_ids": [id_a, id_a]})
        assert dup.status_code == 422

        w0 = client.get(f"/api/projects/{id_a}/watch")
        assert w0.status_code == 200 and w0.json()["enabled"] is False
        w1 = client.post(
            f"/api/projects/{id_a}/watch/start",
            json={"auto_reconcile": False, "debounce_seconds": 3},
        )
        assert w1.status_code == 200 and w1.json()["enabled"] is True

        (repo_a / "auth.py").write_text(
            "import json\n\ndef verify_token(tok: str) -> str:\n    return json.dumps({'ok': bool(tok), 'v': 2})\n",
            encoding="utf-8",
        )
        deadline = monotonic() + 8
        saw_change = False
        while monotonic() < deadline:
            cur = client.get(f"/api/projects/{id_a}/watch").json()
            if "auth.py" in cur["pending_changes"].get("modified", []):
                saw_change = True
                break
            sleep(0.25)
        assert saw_change
        w2 = client.post(f"/api/projects/{id_a}/watch/stop")
        assert w2.status_code == 200 and w2.json()["enabled"] is False and w2.json()["state"] == "stopped"

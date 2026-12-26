"""Verify local Git metadata and exact attributed Graphify change impact."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep

from fastapi.testclient import TestClient

from ri.graphify_product import GraphSnapshot, SnapshotIdentity
from ri.product import create_product_app
from ri.project_git import _git_executable, _impact, git_status


def _git(root, *args):
    executable = _git_executable()
    assert executable is not None
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        [str(executable), "-C", str(root), "-c", "user.name=RI isolated fixture",
         "-c", "user.email=fixture@example.test", "-c", "core.hooksPath=disabled",
         "-c", "commit.gpgSign=false", *args],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=20,
    ).stdout.strip()


def _metadata_digests(root):
    return {path.relative_to(root).as_posix(): (sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in (root / ".git").rglob("*") if path.is_file()}


def _api_runtime(tmp_path, monkeypatch):
    for name in ("origins", "registry", "legacy", "legacy-corpus"):
        (tmp_path / name).mkdir()
    for key, value in {
        "RI_IMPORT_ROOTS": tmp_path / "origins", "RI_PROJECTS_DIR": tmp_path / "registry",
        "RI_DATA_DIR": tmp_path / "legacy", "RI_CODEBASE_PATH": tmp_path / "legacy-corpus",
        "RI_DATABASE_PATH": tmp_path / "legacy/ledger.db", "RI_REDIS_ENABLED": "0",
        "GRAPHIFY_BACKEND": "none", "GRAPHIFY_QUERY_LOG_DISABLE": "1", "GRAPHIFY_OUT": "graphify-out",
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.delenv("RI_DATABASE_URL", raising=False)


def _ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_local_git_and_real_graph_impact(tmp_path, monkeypatch):
    _api_runtime(tmp_path, monkeypatch)
    origin = tmp_path / "origins/service"
    origin.mkdir()
    _git(origin, "init", "-q", "--template=", "--initial-branch=fixture/stable")
    assert Path(_git(origin, "rev-parse", "--show-toplevel")).resolve() == origin
    source = origin / "service.py"
    source.write_text("def compute():\n    return 42\n\ndef use():\n    return compute()\n", encoding="utf-8")
    with TestClient(create_product_app(), base_url="http://127.0.0.1") as client:
        imported = _ok(client.post("/api/projects", json={"path": str(origin)}), 201)
        base = f"/api/projects/{imported['id']}"
        assert _ok(client.get(base + "/git"))["unborn"] is True
        _git(origin, "add", "--", "service.py")
        _git(origin, "commit", "-qm", "Disposable source snapshot")
        head = _git(origin, "rev-parse", "HEAD")
        _git(origin, "pack-refs", "--all")
        prestate = _metadata_digests(origin)
        metadata = _ok(client.get(base + "/git"))
        assert metadata == {"state": "available", "reason": None, "subdirectory": ".",
                            "branch": "fixture/stable", "head": head, "detached": False, "unborn": False}
        assert client.get(base + "/change-impact").status_code == 409
        queued = _ok(client.post(base + "/operations", json={"kind": "index"}), 202)
        deadline = monotonic() + 65
        while monotonic() < deadline:
            job = _ok(client.get(base + "/operations/" + queued["id"]))
            if job["state"] not in {"queued", "running"}:
                break
            sleep(0.15)
        assert job["state"] == "succeeded", job
        source.write_text(source.read_text(encoding="utf-8").replace("42", "43"), encoding="utf-8")
        (origin / "additional.py").write_text("def other(): return 1\n", encoding="utf-8")
        result = _ok(client.get(base + "/change-impact", params={"limit": 1}))
        assert result["changed_file_count"] == 2 and result["matched_file_count"] == 1
        assert result["files"] == [{"path": "additional.py", "change": "added", "in_committed_graph": False}]
        assert result["truncated"] and result["nodes_in_changed_files"] == 3
        assert result["snapshot"]["representation"] == "clustered"
        assert result["snapshot"]["snapshot_sequence"] == 1
        assert _metadata_digests(origin) == prestate

        diff_mod = _ok(client.get(base + "/change-diff", params={"path": "service.py"}))
        assert diff_mod["change"] == "modified" and diff_mod["added_lines"] == 1 and diff_mod["removed_lines"] == 1
        assert any("+    return 43" in ln for ln in diff_mod["diff_lines"])
        assert any("-    return 42" in ln for ln in diff_mod["diff_lines"])
        diff_add = _ok(client.get(base + "/change-diff", params={"path": "additional.py"}))
        assert diff_add["change"] == "added" and diff_add["added_lines"] == 1
        assert client.get(base + "/change-diff", params={"path": "../secret.py"}).status_code == 422

        _git(origin, "update-ref", "--no-deref", "HEAD", head)
        detached = _ok(client.get(base + "/git"))
        assert detached["state"] == "available" and detached["detached"] is True
        assert detached["branch"] is None and detached["head"] == head


def test_impact_exact_scope_and_subdirectory_git_boundary(tmp_path):
    root = tmp_path / "project"
    below = root / "nested"
    below.mkdir(parents=True)
    (root / ".git").write_text("gitdir: ../separate-metadata\n", encoding="ascii")
    assert git_status(below, (below,), tmp_path).state == "not_repository"
    assert git_status(below, (root,), tmp_path).state == "unsupported"
    snapshot = GraphSnapshot(
        root, json.dumps({"nodes": [
            {"id": "root", "source_file": "src/app.py", "community": 3},
            {"id": "nested", "source_file": "nested/src/app.py", "community": 5},
        ]}).encode(),
        SnapshotIdentity(corpus_id="corpus", snapshot_hash="snapshot", snapshot_sequence=1, graph_sha256="g",
                         representation="clustered"), 2,
    )
    impact = _impact(snapshot, {"modified": ["src/app.py"], "added": [], "removed": []}, 10)
    assert impact.nodes_in_changed_files == 1 and impact.communities == [3]
    assert impact.matched_file_count == 1 and not impact.truncated

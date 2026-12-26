"""Exercise managed project isolation, background indexing and restart recovery."""
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient

from ri.product import create_product_app


def _fixture(tmp_path, monkeypatch):
    for name in ("origins", "registry", "legacy", "legacy-corpus"):
        (tmp_path / name).mkdir()
    monkeypatch.setenv("RI_IMPORT_ROOTS", str(tmp_path / "origins"))
    monkeypatch.setenv("RI_PROJECTS_DIR", str(tmp_path / "registry"))
    monkeypatch.setenv("RI_DATA_DIR", str(tmp_path / "legacy"))
    monkeypatch.setenv("RI_CODEBASE_PATH", str(tmp_path / "legacy-corpus"))
    monkeypatch.setenv("RI_DATABASE_PATH", str(tmp_path / "legacy/ledger.db"))
    monkeypatch.delenv("RI_DATABASE_URL", raising=False)
    monkeypatch.setenv("RI_REDIS_ENABLED", "0")
    monkeypatch.setenv("GRAPHIFY_BACKEND", "none")
    monkeypatch.setenv("GRAPHIFY_QUERY_LOG_DISABLE", "1")
    monkeypatch.setenv("GRAPHIFY_OUT", "graphify-out")
    return tmp_path / "origins"


def _ok(reply, status=200):
    assert reply.status_code == status, reply.text
    return reply.json()


def _client():
    return TestClient(create_product_app(), base_url="http://127.0.0.1")


def _operation(client, project, kind):
    return _ok(client.post(f"{project}/operations", json={"kind": kind}), 202)


def _wait(client, project, operation, status="succeeded"):
    deadline = monotonic() + 70
    while monotonic() < deadline:
        result = _ok(client.get(f"{project}/operations/{operation['id']}"))
        if result["state"] not in {"queued", "running"}:
            assert result["state"] == status, result
            return result
        sleep(0.15)
    raise TimeoutError(operation)


def _project(client, root):
    return "/api/projects/" + _ok(client.post("/api/projects", json={"path": str(root)}), 201)["id"]


def test_project_import_index_refresh_and_restart(tmp_path, monkeypatch):
    origins = _fixture(tmp_path, monkeypatch)
    source = origins / "service"
    source.mkdir()
    (source / ".gitignore").write_text("excluded.py\n", encoding="utf8")
    (source / ".env").write_text("FAKE_SECRET_CANARY=skip_this\n", encoding="utf8")
    (source / "excluded.py").write_text("def ignored_symbol(): pass\n", encoding="utf8")
    (source / "service.py").write_text("def compute():\n    return 42\n", encoding="utf8")
    (source / "flow.py").write_text("from service import compute\n\ndef run():\n    return compute()\n", encoding="utf8")
    (source / "README.md").write_text("# Service\n\nFunction lookup fixture.\n", encoding="utf8")
    other = origins / "other"
    other.mkdir()
    (other / "alternate.py").write_text("def unique_to_other(): return 1\n", encoding="utf8")
    with _client() as client:
        assert client.post("/api/projects", json={"path": str(tmp_path)}).status_code == 422
        assert client.get("/api/projects", headers={"Origin": "https://example.com"}).status_code == 403
        project = _project(client, source)
        second = _project(client, other)
        assert _project(client, source) == project
        assert len(_ok(client.get("/api/projects"))["projects"]) == 2
        assert {item["path"] for item in _ok(client.get(project + "/sources"))["files"]} == {
            "service.py", "flow.py", "README.md",
        }
        assert client.get(project + "/source", params={"path": "../ledger.db"}).status_code in {404, 422}
        assert client.post(project + "/workspace/api/bootstrap", json={}).status_code == 409
        assert _wait(client, project, _operation(client, project, "index"))["result"]["bootstrap"]["assertion_count"] > 0
        assert _wait(client, second, _operation(client, second, "index"))["result"]["bootstrap"]["assertion_count"] > 0
        api = project + "/workspace/api"
        old = _ok(client.get(api + "/assertions"))
        assert any(row["predicate"] == "calls" and "compute" in row["object_id"] for row in old)
        other_rows = _ok(client.get(second + "/workspace/api/assertions"))
        assert any("unique_to_other" in row["subject_id"] for row in other_rows)
        assert _ok(client.post(api + "/graphify/query", json={"operation": "def", "name": "compute"}))["outcome"] == "ok"
        assert _ok(client.get(api + "/graphify/architecture"))["communities"]
        assert "def compute" in _ok(client.get(project + "/source", params={"path": "service.py"}))["lines"][0]["text"]
        assert not (source / "graphify-out").exists()
        for name in ("service.py", "flow.py"):
            path = source / name
            path.write_text(path.read_text().replace("compute", "calculate"), encoding="utf8")
        assert _ok(client.get(project + "/changes"))["modified"] == ["flow.py", "service.py"]
        result = _wait(client, project, _operation(client, project, "refresh"))["result"]["reconciliation"]
        assert result["invalidated_count"] > 0 and result["added_count"] > 0 and result["affected_belief_ids"]
        assert result["derived"]["metrics"]["targeted_vs_full_parity"]
        assert _ok(client.get(project + "/changes"))["modified"] == []
        new = _ok(client.get(api + "/assertions"))
        assert any(row["predicate"] == "calls" and "calculate" in row["object_id"] for row in new)
        assert _ok(client.get(api + "/history/system", params={"as_of": result["system_time"]}))
        wiki = _ok(client.post(api + "/graphify/exports/wiki"))
        assert len(client.get(project + "/workspace" + wiki["url"]).content) > 100
    with _client() as client:
        assert len(_ok(client.get("/api/projects"))["projects"]) == 2
        assert _ok(client.get(api + "/assertions")) == new
        assert _ok(client.get(second + "/workspace/api/assertions")) == other_rows
        assert _ok(client.get(project))["operation"]["state"] == "succeeded"


def test_project_operation_duplicate_cancel_and_restart(tmp_path, monkeypatch):
    root = _fixture(tmp_path, monkeypatch)
    (root / "main.py").write_text("def handler(): return 1\n", encoding="utf8")
    with _client() as client:
        project = _project(client, root)
        store = client.app.state.projects
        gate = Event()
        worker = store.worker.submit(gate.wait, 15)
        try:
            queued = _operation(client, project, "index")
            assert client.post(project + "/operations", json={"kind": "index"}).status_code == 409
            result = _ok(client.post(f"{project}/operations/{queued['id']}/cancel"))
            assert result["state"] == "cancelled"
            orphan = _operation(client, project, "index")
            assert orphan["state"] == "queued"
        finally:
            # Simulate an abrupt stop after persisting the operation, before the runner acquires it.
            store.worker.shutdown(wait=False, cancel_futures=True)
            gate.set()
            worker.result(timeout=4)
    with _client() as client:
        assert _ok(client.get(f"{project}/operations/{orphan['id']}"))["state"] == "interrupted"
        assert _wait(client, project, _operation(client, project, "index"))["state"] == "succeeded"


def test_failed_refresh_restores_prior_managed_snapshot(tmp_path, monkeypatch):
    root = _fixture(tmp_path, monkeypatch)
    path = root / "main.py"
    path.write_text("def before(): return 1\n", encoding="utf8")
    with _client() as client:
        project = _project(client, root)
        _wait(client, project, _operation(client, project, "index"))
        old = _ok(client.get(project + "/workspace/api/assertions"))
        store = client.app.state.projects
        app = store.get_app(project.rsplit("/", 1)[-1])

        def fail(_request):
            raise RuntimeError("Injected pre-commit failure")

        monkeypatch.setitem(app.state.project_operations, "reconcile", fail)
        path.write_text("def after(): return 2\n", encoding="utf8")
        failed = _wait(client, project, _operation(client, project, "refresh"), "failed")
        assert "Injected pre-commit failure" in failed["error"]
        assert _ok(client.get(project + "/workspace/api/assertions")) == old
        assert "def before" in _ok(client.get(project + "/source", params={"path": "main.py"}))["lines"][0]["text"]
        assert _ok(client.get(project + "/changes"))["modified"] == ["main.py"]
        assert path.read_text() == "def after(): return 2\n"


def test_deep_path_refresh_rollback_and_cleanup(tmp_path, monkeypatch):
    origins = _fixture(tmp_path, monkeypatch)
    # Keep origin path under 225 chars while pushing the nested rollback target past 255 chars.
    nested = origins / ("deep_" + "a" * 20) / ("pkg_" + "b" * 20) / ("sub_" + "c" * 18)
    nested.mkdir(parents=True)
    target = nested / "step.py"
    target.write_text("def step():\n    return 1\n", encoding="utf8")
    assert len(str(target)) < 240

    with _client() as client:
        project = _project(client, origins)
        pid = project.rsplit("/", 1)[-1]
        assert _wait(client, project, _operation(client, project, "index"))["state"] == "succeeded"

        app = client.app.state.projects.get_app(pid)
        original_reconcile = app.state.project_operations["reconcile"]

        def fail_once(_request):
            raise RuntimeError("Simulated rollback failure on long path")

        monkeypatch.setitem(app.state.project_operations, "reconcile", fail_once)
        target.write_text("def step():\n    return 2\n", encoding="utf8")
        failed = _wait(client, project, _operation(client, project, "refresh"), "failed")
        assert "Simulated rollback failure on long path" in failed["error"]

        # Exercise explicit \\?\ extended-length cleanup on a nested previous/ tree > 260 chars.
        store = client.app.state.projects
        deep_prev = store._directory(pid) / "previous" / ("pad_" + "x" * 60) / ("pad_" + "y" * 60)
        os.makedirs("\\\\?\\" + str(deep_prev), exist_ok=True)
        with open("\\\\?\\" + str(deep_prev / "leaf.txt"), "w", encoding="utf8") as fh:
            fh.write("ok")
        assert len(str(deep_prev / "leaf.txt")) > 260
        store._remove(store._directory(pid) / "previous", store._directory(pid))
        assert not (store._directory(pid) / "previous").exists()

        # Restore working reconcile and confirm cleanup + clean refresh succeed cleanly.
        monkeypatch.setitem(app.state.project_operations, "reconcile", original_reconcile)
        refreshed = _wait(client, project, _operation(client, project, "refresh"), "succeeded")
        assert refreshed["state"] == "succeeded"
        rel = target.relative_to(origins).as_posix()
        preview = _ok(client.get(project + "/source", params={"path": rel}))
        assert any("return 2" in row["text"] for row in preview["lines"])


def test_extract_ignores_inherited_stdin_pipe(tmp_path):
    """Extraction and presentation must not deadlock when launched with a blocking parent stdin pipe."""
    corp = tmp_path / "corp"
    corp.mkdir()
    (corp / "sample.py").write_text("def ping():\n    return 1\n", encoding="utf8")
    backend = Path(__file__).resolve().parents[1]
    child_code = (
        "import os, sys, threading; "
        f"sys.path.insert(0, {str(backend)!r}); "
        "threading.Thread(target=lambda: os.read(sys.stdin.fileno(), 1), daemon=True).start(); "
        "from ri.live_pipeline import run_graphify_extract; "
        f"g, m = run_graphify_extract({str(corp)!r}, force=True, timeout=15); "
        "assert g.is_file() and m.is_file()"
    )
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["RI_VERIFICATION_ROOT"] = str(tmp_path)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", child_code],
        cwd=str(backend),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
        text=True,
    )
    try:
        out, _ = proc.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError("Graphify extraction blocked on inherited stdin pipe")
    assert proc.returncode == 0, out


def test_operation_terminal_states_release_lock_before_visibility_and_reject_active_races(tmp_path, monkeypatch):
    origins = _fixture(tmp_path, monkeypatch)
    source = origins / "svc"
    source.mkdir()
    mod = source / "service.py"
    mod.write_text("def compute():\n    return 1\n", encoding="utf8")

    with _client() as client:
        store = client.app.state.projects
        project = _project(client, source)
        pid = project.rsplit("/", 1)[-1]
        orig_update = store._update

        # 1. Immediately upon seeing terminal state="succeeded", operation_lock must already be free.
        succeeded_committed = Event()
        client_checked_success = Event()
        seen_success = {}

        def observe_success(operation_id, state, stage, *, error=None, result=None):
            orig_update(operation_id, state, stage, error=error, result=result)
            if state == "succeeded" and not succeeded_committed.is_set():
                succeeded_committed.set()
                assert client_checked_success.wait(5), "Timed out waiting for cross-thread post-success checks"

        monkeypatch.setattr(store, "_update", observe_success)
        op1 = _operation(client, project, "index")
        assert succeeded_committed.wait(70)
        try:
            op_view = _ok(client.get(f"{project}/operations/{op1['id']}"))
            assert op_view["state"] == "succeeded"
            seen_success["wm"] = client.get(f"{project}/work-memory")
            seen_success["query"] = client.post(
                f"{project}/workspace/api/graphify/query",
                json={"operation": "def", "name": "compute"},
            )
            seen_success["next_op"] = client.post(f"{project}/operations", json={"kind": "refresh"})
        finally:
            client_checked_success.set()

        assert seen_success["wm"].status_code == 200, seen_success["wm"].text
        assert seen_success["query"].status_code == 200 and seen_success["query"].json()["outcome"] == "ok"
        assert seen_success["next_op"].status_code == 202, seen_success["next_op"].text
        _wait(client, project, seen_success["next_op"].json(), "succeeded")

        # 2. Genuinely active operation keeps mutual exclusion intact (409 busy/active), then frees on completion.
        monkeypatch.setattr(store, "_update", orig_update)
        app = store.get_app(pid)
        orig_pres = app.state.project_operations["presentation"]
        entered_active = Event()
        release_active = Event()

        def paused_presentation():
            entered_active.set()
            assert release_active.wait(15)
            return orig_pres()

        monkeypatch.setitem(app.state.project_operations, "presentation", paused_presentation)
        mod.write_text("def compute():\n    return 2\n", encoding="utf8")
        op_active = _operation(client, project, "refresh")
        assert entered_active.wait(30)
        try:
            assert client.post(f"{project}/operations", json={"kind": "refresh"}).status_code == 409
            busy_wm = client.get(f"{project}/work-memory")
            assert busy_wm.status_code == 409
            assert busy_wm.json()["detail"]["code"] in {"project_unavailable", "project_busy"}
        finally:
            release_active.set()
        _wait(client, project, op_active, "succeeded")
        assert client.get(f"{project}/work-memory").status_code == 200

        # 3. Failed operation releases lock before terminal state="failed" is visible and preserves valid state.
        monkeypatch.setitem(app.state.project_operations, "presentation", orig_pres)
        orig_reconcile = app.state.project_operations["reconcile"]

        def fail_reconcile(_req):
            raise RuntimeError("Simulated lock recovery failure")

        failed_committed = Event()
        client_checked_failed = Event()
        seen_failed = {}

        def observe_failure(operation_id, state, stage, *, error=None, result=None):
            orig_update(operation_id, state, stage, error=error, result=result)
            if state == "failed" and not failed_committed.is_set():
                failed_committed.set()
                assert client_checked_failed.wait(5)

        monkeypatch.setitem(app.state.project_operations, "reconcile", fail_reconcile)
        monkeypatch.setattr(store, "_update", observe_failure)
        mod.write_text("def compute():\n    return 3\n", encoding="utf8")
        op_fail = _operation(client, project, "refresh")
        assert failed_committed.wait(70)
        try:
            assert _ok(client.get(f"{project}/operations/{op_fail['id']}"))["state"] == "failed"
            seen_failed["wm"] = client.get(f"{project}/work-memory")
        finally:
            client_checked_failed.set()
        assert seen_failed["wm"].status_code == 200, seen_failed["wm"].text

        # 4. Subsequent refresh succeeds after failure recovery and queued cancel leaves lock free.
        monkeypatch.setattr(store, "_update", orig_update)
        monkeypatch.setitem(app.state.project_operations, "reconcile", orig_reconcile)
        _wait(client, project, _operation(client, project, "refresh"), "succeeded")

        gate = Event()
        blocker = store.worker.submit(gate.wait, 10)
        try:
            queued = _operation(client, project, "refresh")
            cancelled = _ok(client.post(f"{project}/operations/{queued['id']}/cancel"))
            assert cancelled["state"] == "cancelled"
        finally:
            gate.set()
            blocker.result(timeout=5)
        assert client.get(f"{project}/work-memory").status_code == 200


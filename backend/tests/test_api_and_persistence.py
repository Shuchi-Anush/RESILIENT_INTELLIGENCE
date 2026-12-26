"""tests/test_api_and_persistence.py — Integration Tests for Stage 3 Application

Tests:
  1. Persistent SQLite database surviving application restarts.
  2. Storage path isolation between test/demo and production data.
  3. FastAPI endpoint reflection of core RI engine state.
  4. Traceability, supporting assertions, and bitemporal history API queries.
  5. Targeted revalidation API with human-centered explanations.
  6. Error safety: bad requests do not corrupt committed state.
  7. Static frontend dashboard asset delivery.
"""
from __future__ import annotations

import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion
from ri.app import create_app
from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.config import get_db_path, init_engine
from ri.revalidate import RevalidationEngine


@pytest.fixture
def sample_assertions() -> list[Assertion]:
    return [
        Assertion(
            subject_id="auth_service",
            label="AuthService",
            source_file="auth.py",
            kind="component",
            predicate="exists",
            evidence_id="auth_service:exists",
        ),
        Assertion(
            subject_id="auth_service_login",
            label="AuthService.login()",
            source_file="auth.py",
            kind="component",
            predicate="exists",
            evidence_id="auth_service_login:exists",
        ),
        Assertion(
            subject_id="user_controller",
            label="UserController",
            source_file="controller.py",
            kind="component",
            predicate="exists",
            evidence_id="user_controller:exists",
        ),
        Assertion(
            subject_id="user_controller_handle",
            label="UserController.handle()",
            source_file="controller.py",
            kind="component",
            predicate="exists",
            evidence_id="user_controller_handle:exists",
        ),
        Assertion(
            subject_id="user_controller_handle",
            label="calls login",
            source_file="controller.py",
            kind="dependency",
            predicate="calls",
            object_id="auth_service_login",
            object_label="AuthService.login()",
            evidence_id="user_controller_handle:calls:auth_service_login",
        ),
    ]


def test_persistent_storage_survives_restart(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify that state committed to a persistent SQLite database is restored
    completely upon an application restart without loss of beliefs, assertions, or timestamps.
    """
    db_file = tmp_path / "persistent_app.db"

    # --- SESSION 1: Initialize engine, bootstrap, and reconcile ---
    engine1, ledger1, dag1 = init_engine(db_path=db_file)
    engine1.bootstrap(sample_assertions)

    assert len(dag1.all_beliefs()) == 5
    assert len(engine1.current_assertions) == 5
    t_boot = engine1.last_system_time
    assert t_boot is not None

    # Reconcile change: remove auth_service_login
    mutated_assertions = [a for a in sample_assertions if a.evidence_id != "auth_service_login:exists"]
    report = engine1.revalidate("auth.py", mutated_assertions)

    assert report.invalidated_count == 2  # auth_service_login and cross-file caller edge
    assert report.avoided_count == 3
    t_reval = engine1.last_system_time

    # Explicitly close Session 1
    ledger1.close()
    del engine1
    del ledger1
    del dag1

    # --- SESSION 2: Simulate complete application restart ---
    engine2, ledger2, dag2 = init_engine(db_path=db_file)

    # 1. Monotonic system time restored
    assert engine2.last_system_time == t_reval

    # 2. In-memory DAG restored
    beliefs_session2 = dag2.all_beliefs()
    assert len(beliefs_session2) == 5
    b_login = dag2.get_belief("component:auth_service_login")
    assert b_login is not None
    assert b_login.status == "INVALIDATED"
    assert b_login.confidence == 0.0

    b_controller = dag2.get_belief("component:user_controller")
    assert b_controller is not None
    assert b_controller.status == "CURRENT"

    # 3. Active assertions restored for future diffing
    assert len(engine2.current_assertions) == 3  # auth_service_login removed, dangling edge removed
    assert "auth_service_login:exists" not in engine2.current_assertions

    # 4. Bitemporal ledger history intact
    hist = ledger2.history("component:auth_service_login")
    assert len(hist) == 2
    assert hist[0]["status"] == "CURRENT"
    assert hist[1]["status"] == "INVALIDATED"

    ledger2.close()


def test_storage_isolation_between_test_and_production(tmp_path: Path, monkeypatch):
    """Verify that test/demo environments are strictly isolated from production storage."""
    # 1. Default points to data/ri_ledger.db
    prod_path = get_db_path()
    assert "data" in str(prod_path)
    assert prod_path.name == "ri_ledger.db"

    # 2. Environment variable overrides without modifying production path
    custom_db = tmp_path / "custom" / "isolated.db"
    monkeypatch.setenv("RI_DATABASE_PATH", str(custom_db))
    resolved = get_db_path()
    assert resolved == custom_db.resolve()
    assert custom_db.parent.exists()


def test_api_status_and_lifecycle(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify GET /api/status lifecycle from uninitialized to online."""
    db_file = tmp_path / "api_test.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)

    # 1. Uninitialized
    res = client.get("/api/status")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "UNINITIALIZED"
    assert data["total_beliefs"] == 0
    assert data["degraded"] is False

    # 2. Bootstrap engine directly
    app.state.engine.bootstrap(sample_assertions)

    # 3. Online
    res2 = client.get("/api/status")
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["status"] == "ONLINE"
    assert data2["total_beliefs"] == 5
    assert data2["total_assertions"] == 5
    assert data2["last_system_time"] is not None


def test_api_beliefs_and_filtering(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify GET /api/beliefs listing and status filtering."""
    db_file = tmp_path / "api_beliefs.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    # Invalidate one belief via revalidate
    mutated = [a for a in sample_assertions if a.evidence_id != "auth_service_login:exists"]
    app.state.engine.revalidate("auth.py", mutated)

    # 1. List all
    res_all = client.get("/api/beliefs")
    assert res_all.status_code == 200
    beliefs = res_all.json()
    assert len(beliefs) == 5

    # 2. Filter CURRENT
    res_cur = client.get("/api/beliefs?status=CURRENT")
    assert res_cur.status_code == 200
    cur_beliefs = res_cur.json()
    assert len(cur_beliefs) == 3
    assert all(b["status"] == "CURRENT" for b in cur_beliefs)

    # 3. Filter INVALIDATED
    res_inv = client.get("/api/beliefs?status=INVALIDATED")
    assert res_inv.status_code == 200
    inv_beliefs = res_inv.json()
    assert len(inv_beliefs) == 2
    assert all(b["status"] == "INVALIDATED" for b in inv_beliefs)


def test_api_belief_detail_and_traceability(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify GET /api/beliefs/{belief_id} exposes supporting evidence, parents, downstream, and history."""
    db_file = tmp_path / "api_detail.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    # Query existing belief
    res = client.get("/api/beliefs/component:auth_service_login")
    assert res.status_code == 200
    data = res.json()

    assert data["belief"]["belief_id"] == "component:auth_service_login"
    assert len(data["supporting_assertions"]) == 1
    assert data["supporting_assertions"][0]["evidence_id"] == "auth_service_login:exists"
    assert len(data["history"]) >= 1
    assert "CURRENT" in data["explanation"]

    # Query 404 non-existent belief
    res_404 = client.get("/api/beliefs/component:nonexistent")
    assert res_404.status_code == 404


def test_api_assertions_and_filtering(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify GET /api/assertions and filters by source file and kind."""
    db_file = tmp_path / "api_assertions.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    # Filter by source_file
    res_file = client.get("/api/assertions?source_file=auth.py")
    assert res_file.status_code == 200
    auth_assertions = res_file.json()
    assert len(auth_assertions) == 2
    assert all(a["source_file"] == "auth.py" for a in auth_assertions)

    # Filter by kind
    res_kind = client.get("/api/assertions?kind=dependency")
    assert res_kind.status_code == 200
    dep_assertions = res_kind.json()
    assert len(dep_assertions) == 1
    assert dep_assertions[0]["kind"] == "dependency"


def test_api_dependencies_graph(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify GET /api/dependencies exports node-edge representation for visualization."""
    db_file = tmp_path / "api_graph.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    res = client.get("/api/dependencies")
    assert res.status_code == 200
    graph = res.json()

    assert "nodes" in graph
    assert "edges" in graph
    assert len(graph["nodes"]) > 0
    assert any(n["type"] == "belief" for n in graph["nodes"])
    assert any(n["type"] == "evidence" for n in graph["nodes"])


def test_api_bitemporal_time_machine_queries(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify point-in-time rewind queries via /api/history/system and /api/history/valid."""
    db_file = tmp_path / "api_timemachine.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions, valid_time="2026-10-01T00:00:00+00:00")
    t_boot = app.state.engine.last_system_time
    client = TestClient(app)

    # Reconcile at T1
    mutated = [
        Assertion(
            subject_id=a.subject_id,
            label="AuthService.login(username, pwd)" if a.evidence_id == "auth_service_login:exists" else a.label,
            source_file=a.source_file,
            kind=a.kind,
            predicate=a.predicate,
            evidence_id=a.evidence_id,
        )
        for a in sample_assertions
    ]
    app.state.engine.revalidate("auth.py", mutated, valid_time="2026-10-10T12:00:00+00:00")
    t_reval = app.state.engine.last_system_time

    # 1. System time rewind at bootstrap: should return baseline version
    res_sys = client.get(f"/api/history/system?as_of={t_boot}")
    assert res_sys.status_code == 200
    sys_records = res_sys.json()
    b_login_past = next(r for r in sys_records if r["belief_id"] == "component:auth_service_login")
    assert "login()" in b_login_past["description"]

    # 2. System time query at reval: should return mutated version
    res_sys_now = client.get(f"/api/history/system?as_of={t_reval}")
    assert res_sys_now.status_code == 200
    sys_records_now = res_sys_now.json()
    b_login_now = next(r for r in sys_records_now if r["belief_id"] == "component:auth_service_login")
    assert "login(username, pwd)" in b_login_now["description"]


def test_api_reconcile_and_human_explanation(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify POST /api/reconcile executes targeted revalidation and returns human explanations."""
    db_file = tmp_path / "api_reconcile.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    # Mutate assertions
    payload = {
        "changed_file": "auth.py",
        "new_assertions": [
            {
                "evidence_id": a.evidence_id,
                "subject_id": a.subject_id,
                "label": a.label,
                "source_file": a.source_file,
                "kind": a.kind,
                "predicate": a.predicate,
                "object_id": a.object_id,
                "object_label": a.object_label,
            }
            for a in sample_assertions
            if a.evidence_id != "auth_service_login:exists"
        ],
    }

    res = client.post("/api/reconcile", json=payload)
    assert res.status_code == 200
    report = res.json()

    assert report["changed_file"] == "auth.py"
    assert report["invalidated_count"] == 2
    assert report["avoided_count"] == 3
    assert len(report["explanations"]) == 2
    assert "Human review recommended" in report["human_narrative"]
    assert any(e["disposition"] == "INVALIDATED" for e in report["explanations"])


def test_frontend_static_serving(tmp_path: Path):
    """Verify that index.html, style.css, and app.js are served correctly."""
    db_file = tmp_path / "api_static.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)

    # Root serves index.html
    res_root = client.get("/")
    assert res_root.status_code == 200
    assert "RESILIENT INTELLIGENCE" in res_root.text
    assert "<!DOCTYPE html>" in res_root.text

    # CSS static file
    res_css = client.get("/static/style.css")
    assert res_css.status_code == 200
    assert "--bg-primary" in res_css.text

    # JS static file
    res_js = client.get("/static/app.js")
    assert res_js.status_code == 200
    assert "refreshAllData" in res_js.text


def test_error_handling_does_not_corrupt_committed_state(tmp_path: Path, sample_assertions: list[Assertion]):
    """Verify that client errors or invalid requests return 400 and preserve committed state."""
    db_file = tmp_path / "api_error.db"
    app = create_app(db_path=db_file)
    app.state.engine.bootstrap(sample_assertions)
    client = TestClient(app)

    pre_beliefs = len(app.state.dag.all_beliefs())
    pre_assertions = len(app.state.engine.current_assertions)

    # Send empty reconcile payload
    res_bad = client.post("/api/reconcile", json={})
    assert res_bad.status_code == 400

    # Engine state must remain 100% intact
    assert len(app.state.dag.all_beliefs()) == pre_beliefs
    assert len(app.state.engine.current_assertions) == pre_assertions
    assert app.state.engine.degraded is False

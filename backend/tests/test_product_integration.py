"""Product route, concurrency and optional Redis projection regressions."""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Barrier, Event
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion
from ri.app import create_app
from ri.derivation import RuleSpec
from ri.projection_cache import ProjectionCache


class CacheDouble:
    def __init__(self):
        self.values = {}
        self.gets = []
        self.sets = []
        self.outage = False

    def get(self, key):
        self.gets.append(key)
        if self.outage:
            raise TimeoutError()
        return self.values.get(key)

    def set(self, key, value, *, ex):
        self.sets.append((key, ex))
        self.values[key] = value


def claim(name):
    return Assertion(name, name, "a.py", "component", "exists")


def create_local_app(tmp_path, *, cache=None):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    return create_app(tmp_path / "product.db", corpus, projection_cache=cache)


def test_cache_hits_snapshot_invalidation_bypass_and_outage(tmp_path):
    client = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(client))
    with TestClient(app) as api:
        first = api.get("/api/status").json()
        assert first["status"] == "UNINITIALIZED"
        assert api.get("/api/status").json() == first
        assert len(client.gets) == 2 and len(client.sets) == 1
        assert client.sets[0][0].startswith("ri:v1:proj:unbound:0:")
        assert client.sets[0][1] == 300
        assert api.get("/api/status", headers={"X-RI-Cache-Bypass": "1"}).json() == first
        assert len(client.gets) == 2
        assert api.post("/api/bootstrap").status_code == 200
        assert api.get("/api/status").json()["status"] == "ONLINE"
        online = api.get("/api/assertions").json()
        assert online
        initial_key = client.gets[-1]
        notes = online[0]
        notes["source_locations"] = ["a.py:L99"]
        seq_before = app.state.ledger.get_binding().snapshot_sequence
        updated = api.post("/api/reconcile", json={"new_assertions": online})
        assert updated.status_code == 200, updated.text
        assert updated.json()["provenance_updated_count"] == 1
        assert app.state.ledger.get_binding().snapshot_sequence == seq_before + 1
        online = api.get("/api/assertions").json()
        assert online[0]["source_locations"] == ["a.py:L99"]
        assert client.gets[-1] != initial_key
        previous_key = client.gets[-1]
        previous_set_count = len(client.sets)
        ledger = app.state.ledger
        with pytest.raises(RuntimeError, match="injected"):
            with ledger.transaction():
                ledger.update_snapshot_lineage("uncommitted")
                raise RuntimeError("injected")
        assert api.get("/api/assertions").json() == online
        assert client.gets[-1] == previous_key and len(client.sets) == previous_set_count
        (app.state.codebase_path / "a.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        result = api.post("/api/reconcile", json={"changed_file": "a.py"})
        assert result.status_code == 200
        assert api.get("/api/assertions").json() != online
        assert client.gets[-1] != previous_key
        client.outage = True
        assert api.get("/api/status").json()["cache_backend"] == "unavailable_fallback"
        assert api.get("/api/assertions").status_code == 200


def test_disabled_cache_preserves_core_api(tmp_path, monkeypatch):
    monkeypatch.delenv("RI_REDIS_ENABLED", raising=False)
    app = create_local_app(tmp_path)
    with TestClient(app) as api:
        assert api.get("/api/status").json()["cache_backend"] == "disabled"
        assert api.get("/api/assertions").json() == []


def test_pending_results_bypass_cache_and_are_not_current(tmp_path, monkeypatch):
    client = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(client))
    with TestClient(app, raise_server_exceptions=False) as api:
        evidence = claim("a")
        app.state.engine.bootstrap([evidence])
        app.state.registry.register(RuleSpec("derived:manual/a%2Fb", "DIRECT_EXACT", {},
                                             frozenset([evidence.evidence_id]), frozenset()))
        app.state.derived_engine.bootstrap_derived()
        assert api.get("/api/beliefs?status=CURRENT").status_code == 200
        assert client.gets
        old_gets = list(client.gets)
        derived = app.state.derived_engine
        def fault(*args, **kwargs):
            raise RuntimeError("injected derived failure")
        monkeypatch.setattr(derived, "_persist_derived", fault)
        response = api.post("/api/reconcile", json={"new_assertions": []})
        assert response.status_code == 409
        assert api.get("/api/status").json()["derived_pending"] is True
        assert api.get("/api/derived-metrics").json()["pending_revalidation"] is True
        assert api.get("/api/beliefs?status=CURRENT").json() == []
        ident = quote("derived:manual/a%2Fb", safe="")
        detail = api.get("/api/beliefs/" + ident).json()
        assert detail["belief"]["pending_revalidation"] is True
        assert detail["belief"]["status"] != "CURRENT"
        assert api.get("/api/derived/" + ident).json()["pending_revalidation"] is True
        assert client.gets == old_gets


def test_reconciliations_serialize_through_derived_commit(tmp_path, monkeypatch):
    app = create_local_app(tmp_path)
    item = claim("a")
    app.state.engine.bootstrap([item])
    app.state.derived_engine.bootstrap_derived()
    start = Barrier(2)
    entered = Event()
    release = Event()
    seen = []
    original = app.state.derived_engine.evaluate_derived

    def observe(report, **kwargs):
        seen.append(report)
        if len(seen) == 1:
            entered.set()
            assert release.wait(15)
        return original(report, **kwargs)

    monkeypatch.setattr(app.state.derived_engine, "evaluate_derived", observe)
    with TestClient(app) as api, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(api.post, "/api/reconcile", json={"new_assertions": []})
        assert entered.wait(15)
        def call_second():
            start.wait(15)
            return api.post("/api/derived/reconcile", json={"new_assertions": []})
        second = pool.submit(call_second)
        start.wait(15)
        try:
            assert not second.done()
            assert len(seen) == 1
        finally:
            release.set()
        assert first.result(timeout=15).status_code == 200
        assert second.result(timeout=15).status_code == 200
        assert len(seen) == 2
        assert not app.state.ledger.is_derived_pending()


def test_presentation_downloads_are_bound_to_evidence_snapshot(tmp_path):
    app = create_local_app(tmp_path)
    with TestClient(app) as api:
        assert api.post("/api/presentation").status_code == 409
        assert api.post("/api/bootstrap").status_code == 200
        corpus = app.state.codebase_path
        raw = corpus / "graphify-out/graph.json"
        before = raw.read_bytes()
        presentation = api.post("/api/presentation")
        assert presentation.status_code == 200, presentation.text
        assert raw.read_bytes() == before
        for kind in ("clustered_graph", "html", "report"):
            retrieved = api.get(presentation.json()[kind])
            assert retrieved.status_code == 200 and retrieved.content
            assert retrieved.headers["x-content-type-options"] == "nosniff"
        assert "attachment" in api.get(presentation.json()["html"]).headers["content-disposition"]
        assert api.get("/api/presentation/manifest.json").status_code == 404
        assert api.get("/api/presentation/%2e%2e%2fgraphify-out%2fgraph.json").status_code == 404
        (corpus / "a.py").write_text("def b():\n    return 2\n", encoding="utf-8")
        assert api.post("/api/presentation").status_code == 409
        assert api.post("/api/reconcile", json={"changed_file": "a.py"}).status_code == 200
        assert api.get(presentation.json()["html"]).status_code == 404


def test_derived_alias_keeps_bound_explicit_assertion_contract(tmp_path):
    app = create_local_app(tmp_path)
    with TestClient(app) as api:
        assert api.post("/api/bootstrap").status_code == 200
        response = api.post("/api/derived/reconcile", json={"new_assertions": api.get("/api/assertions").json()})
        assert response.status_code == 200, response.text
        assert response.json()["base"]["invalidated_count"] == 0
        assert "metrics" in response.json()

def test_actual_redis_driver_falls_back_on_refused_loopback_connection(tmp_path, monkeypatch):
    monkeypatch.setenv("RI_REDIS_ENABLED", "1")
    if os.environ.get("RI_TEST_REDIS_URL"):
        pytest.skip("Run the refused-connection check with the isolated service offline")
    monkeypatch.setenv("RI_REDIS_URL", "redis://127.0.0.1:56379/0")
    app = create_local_app(tmp_path)
    with TestClient(app) as api:
        result = api.get("/api/status")
        assert result.status_code == 200
        assert result.json()["cache_backend"] == "unavailable_fallback"
        assert api.get("/api/assertions").json() == []


def test_live_redis_projection_round_trip(tmp_path, monkeypatch):
    url = os.environ.get("RI_TEST_REDIS_URL")
    if not url:
        pytest.skip("No isolated live Redis fixture available")
    if url != "redis://127.0.0.1:56379/0":
        pytest.fail("Select the dedicated loopback Redis fixture")
    from redis import Redis

    monkeypatch.setenv("RI_REDIS_ENABLED", "1")
    monkeypatch.setenv("RI_REDIS_URL", url)
    app = create_local_app(tmp_path)
    with Redis.from_url(url, socket_timeout=.15, socket_connect_timeout=.15) as server:
        assert server.ping()
    with TestClient(app) as api:
        assert api.get("/api/status").json()["cache_backend"] == "redis"
        assert api.get("/api/status").json()["status"] == "UNINITIALIZED"
        assert api.post("/api/bootstrap").status_code == 200
        assert api.get("/api/status").json()["status"] == "ONLINE"

def test_wrong_corpus_rejection_does_not_recover_pending_state(tmp_path):
    app = create_local_app(tmp_path)
    with TestClient(app) as api:
        assert api.post("/api/bootstrap").status_code == 200
        ledger = app.state.ledger
        ledger.mark_derived_pending()
        binding = ledger.get_binding()
        other = tmp_path / "different_corpus"
        other.mkdir()
        result = api.post("/api/reconcile", json={"codebase_path": str(other)})
        assert result.status_code == 409
        assert ledger.get_binding() == binding
        assert ledger.is_derived_pending()

def test_graphify_redirected_output_is_rejected_before_extraction(tmp_path, monkeypatch):
    app = create_local_app(tmp_path)
    redirected = tmp_path / "redirected"
    monkeypatch.setenv("GRAPHIFY_OUT", str(redirected))
    with TestClient(app) as api:
        response = api.post("/api/bootstrap")
        assert response.status_code == 500
        assert "local graphify-out" in response.json()["detail"]
        assert app.state.ledger.get_binding() is None
    assert not redirected.exists()

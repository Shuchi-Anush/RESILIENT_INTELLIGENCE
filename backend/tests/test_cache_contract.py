"""Response contract and failure-boundary regression tests for cached API projections."""
import json
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from ri.projection_cache import ProjectionCache
from tests.test_product_integration import CacheDouble, claim, create_local_app


@pytest.mark.parametrize("projection", ["status", "beliefs", "belief_detail", "assertions", "dependencies"])
def test_invalid_cached_projection_rebuilds_from_authoritative_state(tmp_path, projection):
    transport = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(transport))
    app.state.engine.bootstrap([claim("a")])
    app.state.derived_engine.bootstrap_derived()
    belief_id = quote(app.state.dag.all_beliefs()[0].belief_id, safe="")
    route = {
        "status": "/api/status",
        "beliefs": "/api/beliefs",
        "belief_detail": f"/api/beliefs/{belief_id}",
        "assertions": "/api/assertions",
        "dependencies": "/api/dependencies",
    }[projection]

    with TestClient(app, raise_server_exceptions=False) as api:
        baseline = api.get(route)
        assert baseline.status_code == 200
        expected = baseline.json()
        key = transport.sets[-1][0]
        wrong_shape = b"{}" if isinstance(expected, list) else b"[]"
        bad_values = [wrong_shape, b"{", b'{"unused": NaN}']
        if projection == "status":
            bad_values.append(json.dumps({**expected, "total_beliefs": "0"}).encode())
        if isinstance(expected, list):
            bad_values.append(b"[{}]")

        for bad in bad_values:
            transport.values[key] = bad
            writes = len(transport.sets)
            response = api.get(route)
            assert response.status_code == 200, bad
            assert response.json() == expected, bad
            assert len(transport.sets) == writes + 1, bad


def test_valid_hit_bypasses_builder_and_bad_cache_does_not_mask_builder_error(tmp_path, monkeypatch):
    transport = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(transport))
    with TestClient(app) as api:
        expected = api.get("/api/status").json()
        key = transport.sets[-1][0]
        writes = len(transport.sets)

        def fail():
            raise RuntimeError("authoritative projection failed")

        monkeypatch.setattr(app.state.dag, "stats", fail)
        assert api.get("/api/status").json() == expected
        with pytest.raises(RuntimeError, match="authoritative projection failed"):
            api.get("/api/status", headers={"X-RI-Cache-Bypass": "1"})
        transport.values[key] = b"[]"
        with pytest.raises(RuntimeError, match="authoritative projection failed"):
            api.get("/api/status")
        assert len(transport.sets) == writes

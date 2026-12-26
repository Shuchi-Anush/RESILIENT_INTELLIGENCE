"""Internal cache format regression tests. Public JSON stays unchanged."""
import json

import pytest
from fastapi.testclient import TestClient

from ri.projection_cache import ProjectionCache
from tests.test_product_integration import CacheDouble, claim, create_local_app


@pytest.fixture
def seeded(tmp_path):
    transport = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(transport))
    app.state.engine.bootstrap([claim("a")])
    app.state.derived_engine.bootstrap_derived()
    with TestClient(app) as api:
        yield api, transport


@pytest.mark.parametrize("route", ["/api/assertions", "/api/beliefs"])
@pytest.mark.parametrize("legacy", ["empty", "nonempty"])
def test_legacy_array_misses_even_if_valid_for_the_public_response(seeded, route, legacy):
    api, transport = seeded
    expected = api.get(route).json()
    assert expected
    key = transport.sets[-1][0]
    transport.values[key] = b"[]" if legacy == "empty" else json.dumps(expected).encode()
    writes = len(transport.sets)

    response = api.get(route)

    assert response.status_code == 200
    assert response.json() == expected
    assert len(transport.sets) == writes + 1


@pytest.mark.parametrize("route", ["/api/assertions", "/api/beliefs"])
def test_genuine_empty_payload_is_written_and_hit(tmp_path, route):
    transport = CacheDouble()
    app = create_local_app(tmp_path, cache=ProjectionCache(transport))
    with TestClient(app) as api:
        first = api.get(route)
        assert first.status_code == 200 and first.json() == []
        key, ttl = transport.sets[-1]
        cached = json.loads(transport.values[key])
        assert cached == {"version": "ri-projection-1", "key": key, "payload": []}
        assert ttl == 300

        second = api.get(route)
        assert second.status_code == 200 and second.json() == []
        assert transport.gets == [key, key]
        assert len(transport.sets) == 1


@pytest.mark.parametrize("corruption", [
    "projection", "corpus", "snapshot", "epoch", "args", "version", "missing_payload",
    "wrong_field_type", "malformed",
])
def test_incompatible_envelope_misses(seeded, corruption):
    api, transport = seeded
    route = "/api/assertions"
    expected = api.get(route).json()
    assert expected
    key = transport.sets[-1][0]
    envelope = json.loads(transport.values[key])
    if corruption in {"projection", "corpus", "snapshot", "epoch", "args"}:
        parts = key.split(":")
        position = {"corpus": 3, "snapshot": 4, "epoch": 5, "projection": 6, "args": 7}[corruption]
        parts[position] += "-different"
        envelope["key"] = ":".join(parts)
    elif corruption == "version":
        envelope["version"] = "older"
    elif corruption == "missing_payload":
        del envelope["payload"]
    elif corruption == "wrong_field_type":
        envelope["payload"][0]["source_file"] = 7
    transport.values[key] = b'{"version":' if corruption == "malformed" else json.dumps(envelope)
    writes = len(transport.sets)

    assert api.get(route).json() == expected
    assert len(transport.sets) == writes + 1

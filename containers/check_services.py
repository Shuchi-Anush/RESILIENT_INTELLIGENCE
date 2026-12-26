"""Run only in the disposable, network-disabled Linux integration fixture."""
import json
import os
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient
from redis import Redis

from ri.app import create_app
from ri.live_pipeline import resolve_graphify_runtime


def main():
    # The only network interface in this fixture must be private loopback.
    if {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"} or not __debug__:
        raise RuntimeError("Select the isolated services fixture with assertions enabled")
    key = Path("/run/secrets/fixture_password").read_text().strip()
    if len(key) < 32:
        raise RuntimeError("Missing per-run fixture credential")
    corpus = Path("/ri/backend/runtime/corpus")
    with (corpus / "ledger_probe.py").open("x") as source:
        source.write("def value():\n    return 1\n\ndef use():\n    return value()\n")
    os.environ.update(
        RI_DATABASE_URL=f"postgresql://fixture:{quote(key, safe='')}@127.0.0.1:55471/ri_product_parity",
        RI_REDIS_ENABLED="1",
        RI_REDIS_URL="redis://127.0.0.1:56379/0",
    )
    identity = resolve_graphify_runtime()
    with Redis.from_url(os.environ["RI_REDIS_URL"], socket_timeout=2) as redis:
        assert redis.ping()
        with TestClient(create_app()) as api:
            first = api.get("/api/status").raise_for_status().json()
            assert first["db_path"] == "postgresql" and first["status"] == "UNINITIALIZED"
            assert first["cache_backend"] == "redis"
            api.get("/api/status").raise_for_status()
            assert redis.info("stats")["keyspace_hits"] > 0
            receipt = api.post("/api/bootstrap").raise_for_status().json()
            assert receipt["extractor_version"] == identity["version"]
            before = api.get("/api/assertions").raise_for_status().json()
            assert before and api.get("/api/status").json()["status"] == "ONLINE"
        with TestClient(create_app()) as restarted:
            after = restarted.get("/api/assertions", headers={"X-RI-Cache-Bypass": "1"}).raise_for_status()
            assert after.json() == before
            assert restarted.get("/api/status").json()["derived_pending"] is False
    print(json.dumps({"graphify": identity, "redis_hit": True, "postgres_reopen": True,
                      "assertions": len(before), "scope": "single-corpus API"}))


if __name__ == "__main__":
    main()

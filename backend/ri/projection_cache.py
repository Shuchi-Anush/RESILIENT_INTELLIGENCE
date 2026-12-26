"""Optional Redis projections keyed by committed RI state."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from pydantic import TypeAdapter

_LOG = logging.getLogger(__name__)
_ENVELOPE_VERSION = "ri-projection-1"


def _finite_json_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Cached projection contains a non-finite number")
    return number


class ProjectionCache:
    ttl = 300

    def __init__(self, client=None, errors=()):
        self.client = client
        self.errors = (OSError, TimeoutError, *errors)
        self.namespace = uuid4().hex
        self.mode = "redis" if client is not None else "disabled"

    @classmethod
    def from_env(cls):
        if os.environ.get("RI_REDIS_ENABLED", "0") != "1":
            return cls()
        from redis import Redis
        from redis.backoff import NoBackoff
        from redis.exceptions import RedisError
        from redis.retry import Retry

        client = Redis.from_url(
            os.environ.get("RI_REDIS_URL", "redis://127.0.0.1:6379/0"),
            socket_connect_timeout=0.15, socket_timeout=0.15, retry=Retry(NoBackoff(), 0),
        )
        return cls(client, (RedisError,))

    def project(self, name, args, *, response: TypeAdapter, bypass, pending, ledger, revision, build):
        if self.client is None or bypass or pending:
            return build()

        binding = ledger.get_binding()
        corpus = binding.corpus_id if binding else "unbound"
        seq = binding.snapshot_sequence if binding else 0
        snapshot = binding.last_snapshot_hash if binding else ""
        stamp = f"{self.namespace}|{ledger.last_recorded_time()}|{snapshot}|{revision}"
        epoch = hashlib.sha256(stamp.encode()).hexdigest()[:16]
        key = f"ri:v1:proj:{corpus}:{seq}:{epoch}:{name}"
        if args:
            key += ":" + hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()

        try:
            cached = self.client.get(key)
            self.mode = "redis"
        except self.errors as exc:
            self.mode = "unavailable_fallback"
            _LOG.debug("Redis projection read unavailable", extra={"error_type": type(exc).__name__})
            return build()
        if cached is not None:
            try:
                envelope = json.loads(cached, parse_float=_finite_json_number, parse_constant=_finite_json_number)
                if (
                    not isinstance(envelope, dict)
                    or envelope.get("version") != _ENVELOPE_VERSION
                    or envelope.get("key") != key
                    or "payload" not in envelope
                ):
                    raise ValueError("Incompatible projection cache envelope")
                return response.validate_python(envelope["payload"], strict=True)
            except (ValueError, RecursionError):
                _LOG.debug("Ignoring incompatible Redis projection", extra={"projection": name})
        value = build()
        envelope = {"version": _ENVELOPE_VERSION, "key": key, "payload": jsonable_encoder(value)}
        try:
            self.client.set(key, json.dumps(envelope), ex=self.ttl)
        except self.errors as exc:
            self.mode = "unavailable_fallback"
            _LOG.debug("Redis projection write unavailable", extra={"error_type": type(exc).__name__})
        return value

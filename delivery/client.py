"""Read-only public Python client for the running local RI service."""
from dataclasses import dataclass
from importlib.metadata import version
import re
from . import _transport as wire

__version__ = re.sub(r"rc(\d+)$", r"-rc.\1", version("ri-local-client"))


@dataclass(frozen=True)
class Snapshot:
    project: str
    snapshot_hash: str
    snapshot_sequence: int

    @classmethod
    def current(cls, project):
        guide = wire.api(wire.scope(project) + "/v1/guide")
        if guide["project_id"] != project or guide["freshness"] != "current":
            raise ValueError("Select a current RI project")
        return cls(project, **wire.pin(guide))

    def read(self, kind="summary", **params):
        """Return the full scoped response. Discard results on any identity drift."""
        if kind not in {"summary", "research", "architecture", "report", "query", "evidence"}:
            raise ValueError("Unsupported RI read")
        if params.keys() - {"query", "evidence_id"}:
            raise ValueError("Invalid selector")
        pin = dict(snapshot_hash=self.snapshot_hash, snapshot_sequence=self.snapshot_sequence)
        result = wire.read(self.project, pin, kind, **params)
        if result["kind"] != kind or result["freshness"] != "current":
            raise ValueError("RI returned unavailable or stale data")
        return result

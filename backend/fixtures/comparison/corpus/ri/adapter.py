"""ri/adapter.py — GraphifyAdapter

Bridges Graphify's graph.json structural output into RI Assertions.

An Assertion is RI's unit of factual claim about the codebase:
  "Component X exists / depends-on Y / calls Z at location L"

The adapter is intentionally stateless — it reads from a graph file on
demand and returns plain Python dataclasses. Persistence (bitemporal
ledger) is handled upstream by the BeliefDAG/RevalidationEngine.

Public API
----------
  GraphifyAdapter(graph_path, manifest_path=None)
  .load()           -> list[Assertion]
  .file_hash(path)  -> str | None   (ast_hash from manifest)
  .structural_changed_nodes(changed_file) -> list[str]  (node IDs)
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Assertion:
    """A single structural claim extracted from the Graphify graph.

    subject_id   : Graphify node ID of the entity being described
    label        : human-readable label (e.g. "InventoryService")
    source_file  : repo-relative source path ("sample.py")
    kind         : "component" | "dependency"
    predicate    : "exists" | "calls" | "imports" | "references" | "uses" | ...
    object_id    : target node ID when kind=="dependency"; empty string otherwise
    object_label : human-readable target label; empty string otherwise
    evidence_id  : stable ID for this assertion used as an evidence key in RI
    """

    subject_id: str
    label: str
    source_file: str
    kind: str            # "component" | "dependency"
    predicate: str       # "exists" | edge relation string
    object_id: str = ""
    object_label: str = ""
    evidence_id: str = ""

    def __post_init__(self) -> None:
        # Derive a stable evidence_id if not supplied.
        if not self.evidence_id:
            # Use object_setattr because frozen=True prevents direct assignment.
            eid = f"{self.subject_id}:{self.predicate}:{self.object_id}" if self.object_id \
                else f"{self.subject_id}:exists"
            object.__setattr__(self, "evidence_id", eid)


# Edge relations we translate into dependency assertions.
# This is a strict subset of Graphify's DEFAULT_AFFECTED_RELATIONS plus
# structural relations confirmed present in the fixture graph.
_DEPENDENCY_RELATIONS = frozenset(
    {
        "calls",
        "references",
        "imports",
        "imports_from",
        "uses",
        "inherits",
        "extends",
        "implements",
    }
)

# Node file_types we do NOT want as component assertions — rationale nodes
# are supporting evidence only; they don't represent code components.
_SKIP_FILE_TYPES = frozenset({"rationale"})


class GraphifyAdapter:
    """Reads a Graphify graph.json and optional manifest.json and
    produces a canonical list of RI Assertions.

    Parameters
    ----------
    graph_path    : path to the graph.json produced by ``graphify extract``
    manifest_path : path to the manifest.json (optional). When provided,
                    file-level ast_hash values are available via
                    :meth:`file_hash` and used by the revalidation engine.
    """

    def __init__(
        self,
        graph_path: Path | str,
        manifest_path: Optional[Path | str] = None,
    ) -> None:
        self._graph_path = Path(graph_path)
        self._manifest_path = Path(manifest_path) if manifest_path else None
        self._raw: dict = {}
        self._manifest: dict = {}

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def load(self) -> list[Assertion]:
        """Parse graph.json and return all RI Assertions.

        Returns a deterministic, sorted list. Two successive calls on an
        unchanged graph.json are guaranteed to return equal lists.
        """
        self._raw = json.loads(self._graph_path.read_text(encoding="utf-8"))
        if self._manifest_path and self._manifest_path.exists():
            self._manifest = json.loads(
                self._manifest_path.read_text(encoding="utf-8")
            )

        nodes = {n["id"]: n for n in self._raw.get("nodes", [])}
        edges = self._raw.get("links", self._raw.get("edges", []))

        assertions: list[Assertion] = []

        # 1. Component assertions: one "exists" assertion per code node.
        for node_id, data in nodes.items():
            if data.get("file_type") in _SKIP_FILE_TYPES:
                continue
            assertions.append(
                Assertion(
                    subject_id=node_id,
                    label=str(data.get("label", node_id)),
                    source_file=str(data.get("source_file", "")),
                    kind="component",
                    predicate="exists",
                )
            )

        # 2. Dependency assertions: one per structural edge in scope.
        for edge in edges:
            relation = str(edge.get("relation", ""))
            if relation not in _DEPENDENCY_RELATIONS:
                continue
            src = str(edge.get("source", ""))
            tgt = str(edge.get("target", ""))
            if src not in nodes or tgt not in nodes:
                continue
            assertions.append(
                Assertion(
                    subject_id=src,
                    label=str(nodes[src].get("label", src)),
                    source_file=str(edge.get("source_file", nodes[src].get("source_file", ""))),
                    kind="dependency",
                    predicate=relation,
                    object_id=tgt,
                    object_label=str(nodes[tgt].get("label", tgt)),
                )
            )

        # Stable deterministic ordering: evidence_id is derived from node IDs
        # which are stable across runs on the same corpus.
        assertions.sort(key=lambda a: a.evidence_id)
        return assertions

    def file_hash(self, source_file: str) -> Optional[str]:
        """Return the ast_hash for a source file as recorded in manifest.json.

        Returns None when manifest was not provided or the file is absent.
        """
        entry = self._manifest.get(source_file, {})
        return entry.get("ast_hash")

    def structural_changed_nodes(self, changed_file: str) -> list[str]:
        """Return node IDs whose source_file matches changed_file.

        Requires load() to have been called first. Raises RuntimeError if called
        prior to load().
        """
        if not self._raw:
            raise RuntimeError(
                "GraphifyAdapter.load() must be called before querying structural_changed_nodes()"
            )
        return [
            n["id"]
            for n in self._raw.get("nodes", [])
            if n.get("source_file") == changed_file
        ]

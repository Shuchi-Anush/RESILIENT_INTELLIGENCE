"""ri/adapter.py — GraphifyAdapter & Canonical Assertion Bridge

Bridges Graphify's raw (--no-cluster) structural output into deterministic,
source-grounded RI Assertions using ri.canonical_contract.

Public API
----------
  Assertion
  AssertionChangeSet
  diff_assertions(old_map, new_map) -> AssertionChangeSet
  GraphifyAdapter(graph_path, manifest_path=None, *, require_raw=True, dependency_relations=None)
    .load()           -> list[Assertion]
    .file_hash(path)  -> str | None
    .manifest_ast_hashes() -> dict[str, str]
    .structural_changed_nodes(changed_file) -> list[str]
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from ri.canonical_contract import (
    CANONICAL_DEPENDENCY_RELATIONS,
    CONTRACT_VERSION,
    LEGACY_RI_8_RELATIONS,
    CanonicalAssertion,
    CanonicalExtractionResult,
    RepresentationContractError,
    SupportRecord,
    normalize_graph_payload,
    normalize_source_path,
    source_scoped_id,
)

__all__ = [
    "Assertion",
    "AssertionChangeSet",
    "CONTRACT_VERSION",
    "GraphifyAdapter",
    "RepresentationContractError",
    "diff_assertions",
]


@dataclass(frozen=True)
class Assertion:
    """A single canonical structural claim extracted from Graphify.

    Semantic identity fields (checked for semantic revalidation):
      subject_id, label, source_file, kind, predicate, object_id, object_label, evidence_id

    Provenance metadata fields (persisted and updated cleanly without forcing
    semantic belief invalidation on pure line-number shifts):
      subject_kind, object_kind, source_locations, confidence_tier,
      upstream_origin, context, support_records, confidence_calibrated
    """

    subject_id: str
    label: str
    source_file: str
    kind: str            # "component" | "concept" | "dependency"
    predicate: str       # "exists" | supported relation string
    object_id: str = ""
    object_label: str = ""
    evidence_id: str = ""

    subject_kind: str = field(default="", compare=False)
    object_kind: str = field(default="", compare=False)
    source_locations: tuple[str, ...] = field(default=(), compare=False)
    confidence_tier: str = field(default="UNSPECIFIED", compare=False)
    upstream_origin: str = field(default="unknown", compare=False)
    context: str = field(default="", compare=False)
    support_records: tuple[dict[str, Any], ...] = field(default=(), compare=False)
    confidence_calibrated: bool = field(default=False, compare=False)

    def _legacy_id(self) -> str:
        if self.object_id:
            return f"{self.subject_id}:{self.predicate}:{self.object_id}"
        return f"{self.subject_id}:exists"

    def __post_init__(self) -> None:
        if not self.evidence_id:
            object.__setattr__(self, "evidence_id", self._legacy_id())

    def scoped_id(self) -> str:
        return source_scoped_id(self.subject_id, self.predicate, self.object_id, self.source_file)

    def as_bound_assertion(self) -> Assertion:
        """Validate the source-relative key and upgrade an implicit legacy key."""
        source = normalize_source_path(self.source_file)
        if not source or source != self.source_file:
            raise ValueError(f"Bound snapshots require normalized source paths: {self.source_file!r}")
        if self.kind in {"component", "concept"}:
            if self.predicate != "exists" or self.object_id:
                raise ValueError("Existence assertions require the exists predicate without an object")
        elif self.kind != "dependency" or self.predicate not in CANONICAL_DEPENDENCY_RELATIONS or not self.object_id:
            raise ValueError("Dependency assertions require a supported predicate and an object")
        if not self.subject_id:
            raise ValueError("Bound assertions require a subject identifier")
        scoped = self.scoped_id()
        if self.evidence_id not in {scoped, self._legacy_id()}:
            raise ValueError(f"Evidence ID disagrees with the source-scoped assertion: {self.evidence_id!r}")
        return self if self.evidence_id == scoped else replace(self, evidence_id=scoped)

    def semantic_key(self) -> tuple[str, ...]:
        """Return tuple defining semantic assertion content."""
        return (
            self.evidence_id,
            self.subject_id,
            self.label,
            self.source_file,
            self.kind,
            self.predicate,
            self.object_id,
            self.object_label,
        )

    def provenance_key(self) -> tuple[Any, ...]:
        """Return tuple defining non-semantic location and extraction provenance."""
        return (
            self.subject_kind,
            self.object_kind,
            self.source_locations,
            self.confidence_tier,
            self.upstream_origin,
            self.context,
            self.support_records,
            self.confidence_calibrated,
        )


@dataclass(frozen=True)
class AssertionChangeSet:
    """Explicit 5-way Phase C separation of assertion changes across snapshots."""

    added_ids: list[str]
    removed_ids: list[str]
    semantic_changed_ids: list[str]
    provenance_changed_ids: list[str]
    unchanged_ids: list[str]

    @property
    def is_semantically_identical(self) -> bool:
        return not (self.added_ids or self.removed_ids or self.semantic_changed_ids)

    @property
    def is_identical(self) -> bool:
        return self.is_semantically_identical and not self.provenance_changed_ids


def _semantic_mismatch(old_a: Assertion, new_a: Assertion) -> bool:
    if old_a.semantic_key() != new_a.semantic_key():
        return True
    if old_a.subject_kind and new_a.subject_kind and old_a.subject_kind != new_a.subject_kind:
        return True
    if old_a.object_kind and new_a.object_kind and old_a.object_kind != new_a.object_kind:
        return True
    return False


def diff_assertions(
    old_map: dict[str, Assertion],
    new_map: dict[str, Assertion],
) -> AssertionChangeSet:
    """Classify assertions into added, removed, semantic_changed, provenance_changed, and unchanged."""
    old_ids = set(old_map.keys())
    new_ids = set(new_map.keys())

    added_ids = sorted(new_ids - old_ids)
    removed_ids = sorted(old_ids - new_ids)
    common_ids = sorted(old_ids & new_ids)

    semantic_changed: list[str] = []
    provenance_changed: list[str] = []
    unchanged: list[str] = []

    for eid in common_ids:
        old_a = old_map[eid]
        new_a = new_map[eid]
        if _semantic_mismatch(old_a, new_a):
            semantic_changed.append(eid)
        elif old_a.provenance_key() != new_a.provenance_key():
            provenance_changed.append(eid)
        else:
            unchanged.append(eid)

    return AssertionChangeSet(
        added_ids=added_ids,
        removed_ids=removed_ids,
        semantic_changed_ids=semantic_changed,
        provenance_changed_ids=provenance_changed,
        unchanged_ids=unchanged,
    )


def _to_assertion(ca: CanonicalAssertion) -> Assertion:
    return Assertion(
        subject_id=ca.subject_id,
        label=ca.label,
        source_file=ca.source_file,
        kind=ca.kind,
        predicate=ca.predicate,
        object_id=ca.object_id,
        object_label=ca.object_label,
        evidence_id=ca.evidence_id,
        subject_kind=ca.subject_kind,
        object_kind=ca.object_kind,
        source_locations=ca.source_locations,
        confidence_tier=ca.confidence_tier,
        upstream_origin=ca.upstream_origin,
        context=ca.context,
        support_records=tuple(sr.to_dict() for sr in ca.support_records),
        confidence_calibrated=ca.confidence_calibrated,
    )


_DEPENDENCY_RELATIONS = CANONICAL_DEPENDENCY_RELATIONS
_LEGACY_DEPENDENCY_RELATIONS = LEGACY_RI_8_RELATIONS
_SKIP_FILE_TYPES = frozenset({"rationale"})


class GraphifyAdapter:
    """Reads a Graphify graph.json and optional manifest.json and produces
    a canonical list of source-grounded RI Assertions.

    Parameters
    ----------
    graph_path           : path to Graphify graph.json
    manifest_path        : optional path to Graphify manifest.json
    require_raw          : default True (fail-closed on clustered/simplified graphs).
                           Set False only when inspecting pre-existing legacy clustered
                           test fixtures.
    dependency_relations : allowed dependency predicates (defaults to canonical 14-relation set).
    """

    def __init__(
        self,
        graph_path: Path | str,
        manifest_path: Optional[Path | str] = None,
        *,
        require_raw: bool = True,
        dependency_relations: frozenset[str] = CANONICAL_DEPENDENCY_RELATIONS,
    ) -> None:
        self._graph_path = Path(graph_path)
        self._manifest_path = Path(manifest_path) if manifest_path else None
        self._require_raw = require_raw
        self._dependency_relations = dependency_relations
        self._raw: dict[str, Any] = {}
        self._manifest: dict[str, Any] = {}
        self._last_result: Optional[CanonicalExtractionResult] = None

    @property
    def last_result(self) -> Optional[CanonicalExtractionResult]:
        return self._last_result

    @property
    def representation_mode(self) -> str:
        if self._last_result is None:
            return "unloaded"
        return self._last_result.diagnostics.representation_mode

    def load(self) -> list[Assertion]:
        """Parse graph.json through canonical_contract and return sorted Assertions."""
        raw = json.loads(self._graph_path.read_text(encoding="utf-8"))
        manifest = {}
        if self._manifest_path and self._manifest_path.exists():
            manifest = json.loads(
                self._manifest_path.read_text(encoding="utf-8")
            )
        return self.load_payload(raw, manifest)

    def load_payload(self, raw: dict[str, Any], manifest: dict[str, Any]) -> list[Assertion]:
        """Normalize the exact payload already inspected by the producer boundary."""
        canonical_result = normalize_graph_payload(
            raw,
            require_raw=self._require_raw,
            dependency_relations=self._dependency_relations,
        )
        self._raw, self._manifest = raw, manifest
        self._last_result = canonical_result

        assertions = [
            _to_assertion(ca)
            for ca in canonical_result.assertions.values()
        ]
        assertions.sort(key=lambda a: a.evidence_id)
        return assertions

    def file_hash(self, source_file: str) -> Optional[str]:
        """Return the ast_hash for a normalized or exact source_file key in manifest.json."""
        norm = normalize_source_path(source_file) or source_file
        for candidate in (norm, source_file):
            entry = self._manifest.get(candidate)
            if isinstance(entry, dict) and "ast_hash" in entry:
                return entry.get("ast_hash")
        return None

    def manifest_ast_hashes(self) -> dict[str, str]:
        """Return sorted {posix_source_file: ast_hash} pairs from manifest.json."""
        hashes: dict[str, str] = {}
        for key, entry in self._manifest.items():
            if not isinstance(entry, dict):
                continue
            ast_h = entry.get("ast_hash")
            if isinstance(ast_h, str):
                norm = normalize_source_path(key) or str(key)
                hashes[norm] = ast_h
        return dict(sorted(hashes.items()))

    def structural_changed_nodes(self, changed_file: str) -> list[str]:
        """Return non-rationale, non-stub node IDs attributed to changed_file."""
        if not self._raw:
            raise RuntimeError(
                "GraphifyAdapter.load() must be called before querying structural_changed_nodes()"
            )
        target = normalize_source_path(changed_file) or changed_file
        return [
            n["id"]
            for n in self._raw.get("nodes", [])
            if isinstance(n, dict)
            and n.get("file_type") not in _SKIP_FILE_TYPES
            and normalize_source_path(n.get("source_file")) == target
        ]

"""Canonical Graphify evidence normalization contract for RI.

Converts Graphify raw (--no-cluster) graph payloads into deterministic,
source-grounded CanonicalAssertion records without exposing raw Graphify JSON
or presentation artifacts to the domain-independent belief engine.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

CONTRACT_VERSION = "ri-canonical-v3"

CANONICAL_DEPENDENCY_RELATIONS = frozenset({
    "calls",
    "indirect_call",
    "references",
    "imports",
    "imports_from",
    "dynamic_import",
    "re_exports",
    "uses",
    "inherits",
    "extends",
    "implements",
    "mixes_in",
    "embeds",
    "requires",
})

LEGACY_RI_8_RELATIONS = frozenset({
    "calls",
    "references",
    "imports",
    "imports_from",
    "uses",
    "inherits",
    "extends",
    "implements",
})

NON_DEPENDENCY_STRUCTURAL_RELATIONS = frozenset({
    "contains",
    "method",
    "rationale_for",
})

ALLOWED_ENTITY_FILE_TYPES = frozenset({
    "code",
    "concept",
    "document",
    "paper",
    "image",
})

_CONFIDENCE_RANK: dict[str, int] = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    "AMBIGUOUS": 1,
    "UNSPECIFIED": 0,
}

_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]|^\\\\")


@dataclass(frozen=True)
class SupportRecord:
    """Single retained extraction provenance site for an assertion."""

    source_file: str
    source_location: str
    confidence_tier: str
    upstream_origin: str
    context: str
    confidence_score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SupportRecord":
        return cls(
            source_file=str(data.get("source_file", "")),
            source_location=str(data.get("source_location", "")),
            confidence_tier=str(data.get("confidence_tier", "UNSPECIFIED")),
            upstream_origin=str(data.get("upstream_origin", "unknown")),
            context=str(data.get("context", "")),
            confidence_score=float(data.get("confidence_score", 0.0)),
        )


@dataclass(frozen=True)
class CanonicalAssertion:
    """Deterministic, source-grounded structural assertion normalized from Graphify."""

    evidence_id: str
    kind: str                  # "component" | "concept" | "dependency"
    subject_id: str
    label: str
    source_file: str
    predicate: str             # "exists" | supported dependency relation
    object_id: str = ""
    object_label: str = ""
    subject_kind: str = ""     # "code" | "concept" | ...
    object_kind: str = ""      # "" | "code" | "concept" | "external_module_stub" | "external_symbol_stub"
    source_locations: tuple[str, ...] = ()
    confidence_tier: str = "UNSPECIFIED"
    upstream_origin: str = "unknown"
    context: str = ""
    support_records: tuple[SupportRecord, ...] = ()
    confidence_calibrated: bool = False

    def semantic_key(self) -> tuple[str, ...]:
        """Fields whose change alters the semantic truth of this claim."""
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
        """Metadata and location fields updated without invalidating matching semantics."""
        return (
            self.subject_kind,
            self.object_kind,
            self.source_locations,
            self.confidence_tier,
            self.upstream_origin,
            self.context,
            tuple(sr.to_dict() for sr in self.support_records),
            self.confidence_calibrated,
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["source_locations"] = list(self.source_locations)
        d["support_records"] = [sr.to_dict() for sr in self.support_records]
        return d

    def to_ri_legacy_fields(self) -> dict[str, str]:
        """Lossy projection onto the historical 8-column SQLite assertions schema.

        Does NOT preserve source_locations, confidence_tier, upstream_origin,
        context, subject_kind, object_kind, support_records, or calibration flags.
        """
        return {
            "evidence_id": self.evidence_id,
            "subject_id": self.subject_id,
            "label": self.label,
            "source_file": self.source_file,
            "kind": "component" if self.kind in ("component", "concept") else "dependency",
            "predicate": self.predicate,
            "object_id": self.object_id,
            "object_label": self.object_label,
        }


@dataclass(frozen=True)
class RejectedRecord:
    record_id: str
    reason: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExternalStubRecord:
    stub_id: str
    label: str
    file_type: str
    stub_kind: str = "external_module_stub"


@dataclass
class NormalizationDiagnostics:
    representation_mode: str
    total_raw_nodes: int
    total_raw_edges: int
    skipped_rationale_nodes: list[str] = field(default_factory=list)
    external_module_stubs: list[ExternalStubRecord] = field(default_factory=list)
    external_symbol_stubs: list[ExternalStubRecord] = field(default_factory=list)
    rejected_nodes: list[RejectedRecord] = field(default_factory=list)
    skipped_policy_edges: dict[str, int] = field(default_factory=dict)
    rejected_edges: list[RejectedRecord] = field(default_factory=list)
    deduplicated_edge_groups: int = 0
    split_multi_file_edge_groups: int = 0


@dataclass
class CanonicalExtractionResult:
    assertions: dict[str, CanonicalAssertion]
    graph_flags: dict[str, Any]
    diagnostics: NormalizationDiagnostics
    contract_version: str = CONTRACT_VERSION

    def assertion_ids(self) -> set[str]:
        return set(self.assertions.keys())

    def to_canonical_dict(self) -> dict[str, dict[str, Any]]:
        return {eid: self.assertions[eid].to_dict() for eid in sorted(self.assertions)}

    def to_legacy_ri_dict(self, *, only_legacy_8_relations: bool = True) -> dict[str, dict[str, str]]:
        """Explicitly lossy projection helper kept for legacy compatibility comparisons."""
        out: dict[str, dict[str, str]] = {}
        for eid in sorted(self.assertions):
            a = self.assertions[eid]
            if only_legacy_8_relations and a.kind == "dependency" and a.predicate not in LEGACY_RI_8_RELATIONS:
                continue
            out[eid] = a.to_ri_legacy_fields()
        return out


@dataclass
class AssertionMapDiff:
    added_ids: list[str]
    removed_ids: list[str]
    semantic_changed_ids: list[str]
    provenance_changed_ids: list[str]
    unchanged_ids: list[str]
    field_diffs: dict[str, dict[str, tuple[Any, Any]]]

    @property
    def changed_ids(self) -> list[str]:
        return sorted(set(self.semantic_changed_ids) | set(self.provenance_changed_ids))

    @property
    def is_semantically_identical(self) -> bool:
        return not (self.added_ids or self.removed_ids or self.semantic_changed_ids)

    @property
    def is_identical(self) -> bool:
        return not (self.added_ids or self.removed_ids or self.semantic_changed_ids or self.provenance_changed_ids)


class RepresentationContractError(ValueError):
    """Raised when input graph violates raw representation contract preconditions."""


def normalize_source_path(raw_path: Any) -> str:
    """Return canonical POSIX repo-relative path or empty string if missing/unsafe."""
    if not isinstance(raw_path, str):
        return ""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or cleaned in (".", "./"):
        return ""
    if cleaned.startswith("/") or _WINDOWS_ABS_RE.match(cleaned):
        return ""
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        return ""
    parts = PurePosixPath(cleaned).parts
    if any(p in ("", ".", "..") for p in parts):
        return ""
    return "/".join(parts)


def source_scoped_id(subject: str, predicate: str, object_id: str, source_file: str) -> str:
    """Encode separate semantic fields and a normalized source-relative path."""
    fields = (subject, predicate, object_id) if object_id else (subject, predicate)
    claim = ":".join(quote(field, safe="") for field in fields)
    return f"{claim}@{quote(source_file, safe='')}"


def is_external_module_stub(node: dict[str, Any]) -> bool:
    """Distinguish Graphify-minted external module import stubs from semantic concepts."""
    return node.get("external") is True or node.get("type") == "external"


def is_ast_sourceless_symbol_stub(node: dict[str, Any]) -> bool:
    """True for AST-emitted external/builtin type/exception targets lacking a local file."""
    return (
        not is_external_module_stub(node)
        and node.get("_origin") == "ast"
        and node.get("file_type") == "code"
        and node.get("source_file") == ""
        and not str(node.get("source_location") or "").strip()
    )


def normalize_confidence_tier(raw_conf: Any) -> str:
    if isinstance(raw_conf, str):
        upper = raw_conf.strip().upper()
        if upper in ("EXTRACTED", "INFERRED", "AMBIGUOUS"):
            return upper
    return "UNSPECIFIED"


def detect_representation_mode(raw: dict[str, Any]) -> str:
    has_edges = "edges" in raw and isinstance(raw["edges"], list)
    has_links = "links" in raw and isinstance(raw["links"], list)
    has_cluster_community = any(
        isinstance(n, dict) and ("community" in n or "community_name" in n)
        for n in (raw.get("nodes") or [])
    )
    if has_edges and not has_links and not has_cluster_community:
        return "raw_edges"
    if has_links and raw.get("multigraph") is True and not has_cluster_community:
        return "raw_links"
    if has_links and has_cluster_community:
        return "clustered_graph"
    if has_links:
        return "links_unflagged"
    return "unknown"


def _extract_raw_edges(raw: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(raw.get("links"), list):
        return list(raw["links"])
    if isinstance(raw.get("edges"), list):
        return list(raw["edges"])
    return []


def edge_support_sites(edge: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """Expand upstream's folded provenance without inventing site metadata."""
    folded = edge.get("also_seen", [])
    if not isinstance(folded, list) or not all(isinstance(site, dict) for site in folded):
        raise ValueError("Invalid folded Graphify edge provenance")
    sites = [edge]
    for site in folded:
        record = {key: site[key] for key in ("source_file", "source_location", "confidence", "confidence_score")
                  if key in site}
        # Upstream interprets an omitted source_file as the primary edge's file.
        if record.get("source_file") in (None, "") and edge.get("source_file"):
            record["source_file"] = edge["source_file"]
        sites.append(record)
    return tuple(sites)


def _choose_representative(group: list[dict[str, Any]]) -> dict[str, Any]:
    """Select primary edge record deterministically (higher tier/evidence wins)."""
    ordered = sorted(
        group,
        key=lambda e: (
            0 if str(e.get("source_location") or "").strip() else 1,
            str(e.get("source_location") or "").strip(),
            normalize_source_path(e.get("source_file")),
            str(e.get("context") or "").strip(),
            str(e.get("context") or ""),
            str(e.get("_origin") or "unknown"),
        ),
    )

    def _score_key(e: dict[str, Any]) -> tuple[int, int, float]:
        tier = normalize_confidence_tier(e.get("confidence"))
        rank = _CONFIDENCE_RANK.get(tier, 0)
        loc = str(e.get("source_location") or "").strip()
        has_loc = 1 if loc else 0
        try:
            score = float(e.get("confidence_score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        return (rank, has_loc, score)

    return max(ordered, key=_score_key)


def _support_record_for_edge(edge: dict[str, Any], sf: str) -> SupportRecord:
    try:
        score = float(edge.get("confidence_score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return SupportRecord(
        source_file=sf,
        source_location=str(edge.get("source_location") or "").strip(),
        confidence_tier=normalize_confidence_tier(edge.get("confidence")),
        upstream_origin=str(edge.get("_origin") or "unknown"),
        context=str(edge.get("context") or "").strip(),
        confidence_score=score,
    )


def _dedupe_support_records(records: list[SupportRecord]) -> tuple[SupportRecord, ...]:
    unique = {
        (sr.source_file, sr.source_location, sr.confidence_tier, sr.upstream_origin, sr.context, sr.confidence_score): sr
        for sr in records
    }
    ordered = sorted(
        unique.values(),
        key=lambda sr: (
            sr.source_file,
            sr.source_location,
            -_CONFIDENCE_RANK.get(sr.confidence_tier, 0),
            sr.context,
            sr.upstream_origin,
            -sr.confidence_score,
        ),
    )
    return tuple(ordered)


def normalize_graph_payload(
    raw: dict[str, Any],
    *,
    require_raw: bool = True,
    dependency_relations: frozenset[str] = CANONICAL_DEPENDENCY_RELATIONS,
) -> CanonicalExtractionResult:
    """Normalize a loaded Graphify JSON payload into CanonicalExtractionResult."""
    mode = detect_representation_mode(raw)
    source_scoped = mode in ("raw_edges", "raw_links")
    if require_raw and not source_scoped:
        raise RepresentationContractError(
            f"Canonical contract requires raw (--no-cluster) graph; got mode={mode!r}."
        )

    raw_nodes = [n for n in (raw.get("nodes") or []) if isinstance(n, dict)]
    raw_edges = [e for e in _extract_raw_edges(raw) if isinstance(e, dict)]

    diag = NormalizationDiagnostics(
        representation_mode=mode,
        total_raw_nodes=len(raw_nodes),
        total_raw_edges=len(raw_edges),
    )

    valid_entities: dict[str, dict[str, Any]] = {}
    external_stubs: dict[str, ExternalStubRecord] = {}
    symbol_stubs: dict[str, ExternalStubRecord] = {}
    assertions: dict[str, CanonicalAssertion] = {}
    seen_node_ids: set[str] = set()

    # 1. Node classification & component/concept assertion extraction
    for node in raw_nodes:
        nid = str(node.get("id") or "").strip()
        if not nid:
            diag.rejected_nodes.append(
                RejectedRecord("<empty>", "missing_node_id", {"raw_node": node})
            )
            continue
        if source_scoped and nid in seen_node_ids:
            raise RepresentationContractError(f"Ambiguous duplicate raw node ID: {nid}")
        seen_node_ids.add(nid)

        if is_external_module_stub(node):
            sf_check = normalize_source_path(node.get("source_file"))
            if sf_check:
                diag.rejected_nodes.append(
                    RejectedRecord(nid, "contradictory_external_stub_with_source_file", {"source_file": sf_check})
                )
                continue
            external_stubs[nid] = ExternalStubRecord(
                stub_id=nid,
                label=str(node.get("label") or nid),
                file_type=str(node.get("file_type") or "concept"),
                stub_kind="external_module_stub",
            )
            continue

        if is_ast_sourceless_symbol_stub(node):
            symbol_stubs[nid] = ExternalStubRecord(
                stub_id=nid,
                label=str(node.get("label") or nid),
                file_type=str(node.get("file_type") or "code"),
                stub_kind="external_symbol_stub",
            )
            continue

        ft_raw = node.get("file_type")
        if ft_raw == "rationale":
            diag.skipped_rationale_nodes.append(nid)
            continue

        if not isinstance(ft_raw, str) or ft_raw.strip() not in ALLOWED_ENTITY_FILE_TYPES:
            diag.rejected_nodes.append(
                RejectedRecord(nid, f"unsupported_file_type:{ft_raw!r}", {"label": node.get("label")})
            )
            continue

        ft = ft_raw.strip()
        sf = normalize_source_path(node.get("source_file"))
        if not sf:
            diag.rejected_nodes.append(
                RejectedRecord(nid, "missing_source_file", {"file_type": ft, "label": node.get("label")})
            )
            continue

        loc = str(node.get("source_location") or "").strip()
        locs = (loc,) if loc else ()
        origin = str(node.get("_origin") or "unknown")
        tier = "EXTRACTED" if origin == "ast" else normalize_confidence_tier(node.get("confidence"))
        kind = "concept" if ft == "concept" else "component"
        label = str(node.get("label") or nid)
        eid = source_scoped_id(nid, "exists", "", sf) if source_scoped else f"{nid}:exists"
        sr = SupportRecord(
            source_file=sf,
            source_location=loc,
            confidence_tier=tier,
            upstream_origin=origin,
            context="entity_definition",
            confidence_score=float(node.get("confidence_score") or 0.0),
        )

        valid_entities[nid] = {"source_file": sf, "kind": kind, "file_type": ft, "label": label}
        assertions[eid] = CanonicalAssertion(
            evidence_id=eid,
            kind=kind,
            subject_id=nid,
            label=label,
            source_file=sf,
            predicate="exists",
            object_id="",
            object_label="",
            subject_kind=ft,
            object_kind="",
            source_locations=locs,
            confidence_tier=tier,
            upstream_origin=origin,
            context="",
            support_records=(sr,),
            confidence_calibrated=False,
        )

    diag.external_module_stubs = sorted(external_stubs.values(), key=lambda s: s.stub_id)
    diag.external_symbol_stubs = sorted(symbol_stubs.values(), key=lambda s: s.stub_id)
    diag.skipped_rationale_nodes.sort()

    # 2. Edge filtering, validation & grouping by (subject_id, predicate, object_id)
    grouped_by_triple: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for edge in raw_edges:
        rel = str(edge.get("relation") or "").strip()
        if not rel:
            diag.rejected_edges.append(
                RejectedRecord("<missing_relation>", "missing_relation", {"source": edge.get("source"), "target": edge.get("target")})
            )
            continue

        if rel in NON_DEPENDENCY_STRUCTURAL_RELATIONS:
            diag.skipped_policy_edges[rel] = diag.skipped_policy_edges.get(rel, 0) + 1
            continue

        if rel not in dependency_relations:
            diag.rejected_edges.append(
                RejectedRecord(
                    f"{edge.get('source', '')}:{rel}:{edge.get('target', '')}",
                    f"unsupported_relation:{rel}",
                    {"source_file": edge.get("source_file")},
                )
            )
            continue

        src = str(edge.get("source") or "").strip()
        tgt = str(edge.get("target") or "").strip()
        eid = f"{src}:{rel}:{tgt}"

        if src in external_stubs or src in symbol_stubs:
            diag.rejected_edges.append(
                RejectedRecord(eid, "external_stub_subject_ungrounded", {"source": src, "target": tgt})
            )
            continue
        if src not in valid_entities:
            diag.rejected_edges.append(
                RejectedRecord(eid, "missing_source_endpoint", {"source": src, "target": tgt})
            )
            continue
        if tgt not in valid_entities and tgt not in external_stubs and tgt not in symbol_stubs:
            diag.rejected_edges.append(
                RejectedRecord(eid, "missing_target_endpoint", {"source": src, "target": tgt})
            )
            continue

        for site in edge_support_sites(edge) if source_scoped else (edge,):
            edge_sf_raw = site.get("source_file")
            if edge_sf_raw is not None and str(edge_sf_raw).strip() != "":
                sf = normalize_source_path(edge_sf_raw)
            else:
                sf = valid_entities[src]["source_file"]

            if not sf:
                diag.rejected_edges.append(
                    RejectedRecord(eid, "missing_source_file", {"raw_source_file": edge_sf_raw})
                )
                continue

            normalized_edge = dict(site)
            normalized_edge["_norm_sf"] = sf
            grouped_by_triple.setdefault((src, rel, tgt), []).append(normalized_edge)

    # 3. Preserve multi-file independence and aggregate multi-site support cleanly
    for triple in sorted(grouped_by_triple):
        src, rel, tgt = triple
        group = grouped_by_triple[triple]
        by_file: dict[str, list[dict[str, Any]]] = {}
        for item in group:
            by_file.setdefault(str(item["_norm_sf"]), []).append(item)

        multi_file = len(by_file) > 1
        if multi_file:
            diag.split_multi_file_edge_groups += 1

        for sf in sorted(by_file):
            sf_group = by_file[sf]
            if len(sf_group) > 1:
                diag.deduplicated_edge_groups += 1
            rep = _choose_representative(sf_group)
            base_id = f"{src}:{rel}:{tgt}"
            if source_scoped:
                eid = source_scoped_id(src, rel, tgt, sf)
            else:
                # Preserve diagnostic reads of the archived clustered fixture.
                eid = base_id if sf == valid_entities[src]["source_file"] else f"{base_id}@{sf}"
            locs = tuple(sorted({
                str(item.get("source_location")).strip()
                for item in sf_group
                if str(item.get("source_location") or "").strip()
            }))
            supports = _dedupe_support_records([_support_record_for_edge(item, sf) for item in sf_group])

            if tgt in external_stubs:
                obj_label = external_stubs[tgt].label
                obj_kind = "external_module_stub"
            elif tgt in symbol_stubs:
                obj_label = symbol_stubs[tgt].label
                obj_kind = "external_symbol_stub"
            else:
                obj_label = valid_entities[tgt]["label"]
                obj_kind = valid_entities[tgt]["file_type"]

            assertions[eid] = CanonicalAssertion(
                evidence_id=eid,
                kind="dependency",
                subject_id=src,
                label=valid_entities[src]["label"],
                source_file=sf,
                predicate=rel,
                object_id=tgt,
                object_label=obj_label,
                subject_kind=valid_entities[src]["file_type"],
                object_kind=obj_kind,
                source_locations=locs,
                confidence_tier=normalize_confidence_tier(rep.get("confidence")),
                upstream_origin=str(rep.get("_origin") or "unknown"),
                context=str(rep.get("context") or ""),
                support_records=supports,
                confidence_calibrated=False,
            )

    sorted_assertions = {eid: assertions[eid] for eid in sorted(assertions)}
    graph_meta = raw.get("graph") if isinstance(raw.get("graph"), dict) else {}
    flags = {
        "representation_mode": mode,
        "directed": raw.get("directed"),
        "multigraph": raw.get("multigraph"),
        "graphify_version": graph_meta.get("graphify_version"),
        "schema_version": graph_meta.get("schema_version"),
    }
    return CanonicalExtractionResult(
        assertions=sorted_assertions,
        graph_flags=flags,
        diagnostics=diag,
    )


def load_canonical_assertions(
    graph_path: Path | str,
    *,
    require_raw: bool = True,
    dependency_relations: frozenset[str] = CANONICAL_DEPENDENCY_RELATIONS,
) -> CanonicalExtractionResult:
    """Read graph.json from disk and return normalized CanonicalExtractionResult."""
    raw = json.loads(Path(graph_path).read_text(encoding="utf-8"))
    return normalize_graph_payload(
        raw,
        require_raw=require_raw,
        dependency_relations=dependency_relations,
    )


def diff_canonical_maps(
    before: CanonicalExtractionResult,
    after: CanonicalExtractionResult,
) -> AssertionMapDiff:
    """Compare complete CanonicalAssertion maps, separating semantic vs provenance shifts."""
    old_map = before.assertions
    new_map = after.assertions
    old_ids = set(old_map.keys())
    new_ids = set(new_map.keys())

    added = sorted(new_ids - old_ids)
    removed = sorted(old_ids - new_ids)
    common = sorted(old_ids & new_ids)
    semantic_changed: list[str] = []
    provenance_changed: list[str] = []
    unchanged: list[str] = []
    field_diffs: dict[str, dict[str, tuple[Any, Any]]] = {}

    for eid in common:
        old_a = old_map[eid]
        new_a = new_map[eid]
        a_dict = old_a.to_dict()
        b_dict = new_a.to_dict()
        if old_a.semantic_key() != new_a.semantic_key():
            semantic_changed.append(eid)
            field_diffs[eid] = {k: (a_dict[k], b_dict[k]) for k in a_dict if a_dict[k] != b_dict[k]}
        elif old_a.provenance_key() != new_a.provenance_key():
            provenance_changed.append(eid)
            field_diffs[eid] = {k: (a_dict[k], b_dict[k]) for k in a_dict if a_dict[k] != b_dict[k]}
        else:
            unchanged.append(eid)

    return AssertionMapDiff(
        added_ids=added,
        removed_ids=removed,
        semantic_changed_ids=semantic_changed,
        provenance_changed_ids=provenance_changed,
        unchanged_ids=unchanged,
        field_diffs=field_diffs,
    )


def canonical_map_digest(result: CanonicalExtractionResult) -> str:
    """Deterministic SHA-256 over the full canonical assertion map (including provenance)."""
    payload = json.dumps(result.to_canonical_dict(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_representation_continuity(
    baseline: CanonicalExtractionResult,
    current: CanonicalExtractionResult,
) -> bool:
    """Ensure both snapshots satisfied compatible raw non-collapsed contracts."""
    raw_modes = {"raw_edges", "raw_links"}
    return (
        baseline.diagnostics.representation_mode in raw_modes
        and current.diagnostics.representation_mode in raw_modes
    )

"""Bounded, snapshot-scoped exploration of the committed belief DAG."""
from collections import deque
from hashlib import sha256
import json
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field


def format_assertion_statement(item: Any) -> str:
    """Build a concise, unambiguous human statement for an assertion record."""
    subject = str(getattr(item, "label", "") or getattr(item, "subject_id", "") or "").strip()
    predicate = str(getattr(item, "predicate", "") or "").strip()
    obj = str(getattr(item, "object_label", "") or getattr(item, "object_id", "") or "").strip()
    source_file = str(getattr(item, "source_file", "") or "").strip()
    if predicate == "exists":
        return f"{subject} ({source_file})" if source_file else (subject or "exists")
    if obj:
        return f"{subject} {predicate} {obj}".strip()
    return f"{subject} {predicate}".strip() or "assertion"


def _format_belief_fields(item: Any, assertions: dict[str, Any], drv: Any) -> dict[str, Any]:
    """Derive human-readable identity/provenance fields for a belief node."""
    primary = next((assertions[eid] for eid in item.evidence_ids if eid in assertions), None)
    if drv is None and len(item.evidence_ids) <= 1 and primary is not None:
        locs = [str(loc) for loc in (getattr(primary, "source_locations", ()) or ()) if loc]
        return {
            "label": format_assertion_statement(primary)[:160],
            "file": primary.source_file or None,
            "kind": primary.kind or None,
            "predicate": primary.predicate or None,
            "subject_id": primary.subject_id or None,
            "subject_label": primary.label or None,
            "object_id": primary.object_id or None,
            "object_label": primary.object_label or None,
            "object_kind": getattr(primary, "object_kind", "") or None,
            "source_location": locs[0] if locs else None,
            "source_locations": locs,
        }
    bid = str(item.belief_id)
    summary_file = primary.source_file if primary is not None else None
    if drv is not None:
        stem = bid.split(":", 2)[-1] if bid.startswith("derived:") else bid
        label = f"{drv.rule_id}: {stem}" if stem else drv.rule_id
    elif ":" in bid:
        head, rest = bid.split(":", 1)
        label = rest.split("@", 1)[0] if head in {"component", "dependency"} else bid
    else:
        label = bid
    return {"label": label[:160], "file": summary_file}


class Node(BaseModel):
    id: str
    full_id: str
    type: Literal["belief", "evidence"]
    label: str
    status: str | None = None
    pending_revalidation: bool = False
    confidence: float | None = None
    description: str | None = None
    file: str | None = None
    kind: str | None = None
    predicate: str | None = None
    subject_id: str | None = None
    subject_label: str | None = None
    object_id: str | None = None
    object_label: str | None = None
    object_kind: str | None = None
    source_location: str | None = None
    source_locations: list[str] = Field(default_factory=list)
    confidence_tier: str | None = None
    confidence_calibrated: bool | None = None
    upstream_origin: str | None = None
    support_records: list[dict[str, Any]] = Field(default_factory=list)
    support_count: int = 0
    support_record_count: int = 0
    distinct_source_count: int = 0
    rule_id: str | None = None
    research_state: str | None = None
    active_support_count: int = 0
    declared_support_count: int = 0
    valid_from: str | None = None
    valid_to: str | None = None
    system_from: str | None = None
    system_to: str | None = None


class Edge(BaseModel):
    id: str
    source: str
    target: str
    type: Literal["derives", "supports"]


class Summary(BaseModel):
    revision: str
    corpus_id: str | None
    snapshot_hash: str | None
    snapshot_sequence: int | None
    node_count: int
    edge_count: int
    belief_count: int
    evidence_count: int
    unavailable_dependency_count: int
    derived_pending: bool
    derived_error: str | None


class Inventory(BaseModel):
    revision: str
    nodes: list[Node]
    total: int
    next_offset: int | None


class Neighbourhood(BaseModel):
    revision: str
    root_id: str
    nodes: list[Node]
    edges: list[Edge]
    truncated: bool
    limits_reached: list[Literal["depth", "nodes", "edges"]]


class AdjacentPage(BaseModel):
    revision: str
    root_id: str
    nodes: list[Node]
    edges: list[Edge]
    total: int
    next_offset: int | None


def _edge(source: str, target: str) -> Edge:
    kind = "supports" if source.startswith("evidence:") else "derives"
    key = json.dumps((source, target, kind), separators=(",", ":"), ensure_ascii=False)
    return Edge(id=sha256(key.encode("utf8")).hexdigest(), source=source, target=target, type=kind)


class DependencySnapshot:
    """A read projection of one committed engine revision and its pending state."""

    def __init__(self, revision, binding, assertions, beliefs, derived):
        self.nodes: dict[str, Node] = {}
        self.parents: dict[str, tuple[str, ...]] = {}
        children: dict[str, list[str]] = {}
        pending = derived.is_pending
        derived_map = getattr(derived, "derived_beliefs", None) or {}
        for eid, item in assertions.items():
            node_id = "evidence:" + eid
            records = [dict(sr) for sr in getattr(item, "support_records", ()) or ()]
            distinct_sources = {
                str(sr.get("source_file"))
                for sr in records
                if isinstance(sr, dict) and sr.get("source_file")
            }
            if not distinct_sources and getattr(item, "source_file", ""):
                distinct_sources = {item.source_file}
            locs = [str(loc) for loc in (getattr(item, "source_locations", ()) or ()) if loc]
            statement = format_assertion_statement(item)
            self.nodes[node_id] = Node(
                id=node_id,
                full_id=eid,
                type="evidence",
                label=statement[:160],
                description=(f"{statement} — {item.source_file}" if item.source_file else statement)[:320],
                kind=item.kind,
                predicate=item.predicate,
                file=item.source_file,
                subject_id=item.subject_id or None,
                subject_label=item.label or None,
                object_id=item.object_id or None,
                object_label=item.object_label or None,
                object_kind=getattr(item, "object_kind", "") or None,
                source_location=locs[0] if locs else None,
                source_locations=locs,
                confidence_tier=getattr(item, "confidence_tier", "UNSPECIFIED"),
                confidence_calibrated=bool(getattr(item, "confidence_calibrated", False)),
                upstream_origin=getattr(item, "upstream_origin", "unknown"),
                support_records=records[:12],
                support_count=len(records),
                support_record_count=len(records),
                distinct_source_count=len(distinct_sources),
            )
        for item in beliefs:
            node_id = "belief:" + item.belief_id
            drv = derived_map.get(item.belief_id)
            active_ids = drv.active_supports if drv is not None else item.evidence_ids
            declared_ids = drv.evidence_ids if drv is not None else item.evidence_ids
            distinct_belief_sources = {
                assertions[eid].source_file
                for eid in active_ids
                if eid in assertions and getattr(assertions[eid], "source_file", "")
            }
            active_count = len(drv.active_supports) if drv is not None else sum(1 for eid in item.evidence_ids if eid in assertions)
            display_fields = _format_belief_fields(item, assertions, drv)
            self.nodes[node_id] = Node(
                id=node_id,
                full_id=item.belief_id,
                type="belief",
                label=display_fields["label"],
                description=item.description[:320],
                file=display_fields.get("file"),
                kind=display_fields.get("kind"),
                predicate=display_fields.get("predicate"),
                subject_id=display_fields.get("subject_id"),
                subject_label=display_fields.get("subject_label"),
                object_id=display_fields.get("object_id"),
                object_label=display_fields.get("object_label"),
                object_kind=display_fields.get("object_kind"),
                source_location=display_fields.get("source_location"),
                source_locations=display_fields.get("source_locations", []),
                status=item.status,
                pending_revalidation=pending and derived.has_derived_belief(item.belief_id),
                confidence=item.confidence,
                rule_id=(drv.rule_id if drv is not None else ("DIRECT_EXACT" if item.evidence_ids else None)),
                research_state=drv.research_state if drv is not None else None,
                active_support_count=active_count,
                declared_support_count=len(declared_ids),
                support_count=active_count,
                distinct_source_count=len(distinct_belief_sources),
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                system_from=item.system_from,
                system_to=item.system_to,
            )

        edge_count = unavailable = 0
        for item in beliefs:
            target = "belief:" + item.belief_id
            declared = sorted(["belief:" + value for value in item.parent_belief_ids] +
                              ["evidence:" + value for value in item.evidence_ids])
            present = tuple(source for source in declared if source in self.nodes)
            unavailable += len(declared) - len(present)
            self.parents[target] = present
            edge_count += len(present)
            for source in present:
                children.setdefault(source, []).append(target)
        self.children = {source: tuple(sorted(targets)) for source, targets in children.items()}
        self.ordered_nodes = sorted(self.nodes)
        self.summary = Summary(
            revision=revision, corpus_id=binding.corpus_id if binding else None,
            snapshot_hash=binding.last_snapshot_hash if binding else None,
            snapshot_sequence=binding.snapshot_sequence if binding else None,
            node_count=len(self.nodes), edge_count=edge_count, belief_count=len(beliefs),
            evidence_count=len(assertions), unavailable_dependency_count=unavailable,
            derived_pending=pending, derived_error=derived.last_error,
        )

    def node_id(self, node_id):
        if node_id in self.nodes:
            return node_id
        fallback = "belief:" + node_id
        if fallback in self.nodes:
            return fallback
        raise HTTPException(404, "Dependency node is not active in this project snapshot")

    def inventory(self, q, kind, status, offset, limit):
        q = q.strip().casefold()
        page = []
        count = 0
        for node_id in self.ordered_nodes:
            node = self.nodes[node_id]
            if kind != "all" and node.type != kind:
                continue
            if status and not (node.pending_revalidation if status == "PENDING" else node.status == status):
                continue
            if q and not any(
                q in (value or "").casefold()
                for value in (
                    node.full_id,
                    node.label,
                    node.subject_label,
                    node.predicate,
                    node.object_label,
                    node.file,
                    node.description,
                    node.rule_id,
                )
            ):
                continue
            if offset <= count < offset + limit:
                page.append(node)
            count += 1
        return Inventory(revision=self.summary.revision, nodes=page, total=count,
                         next_offset=offset + limit if offset + limit < count else None)

    def adjacent(self, root, direction, offset, limit):
        root = self.node_id(root)
        neighbours = self.parents if direction == "parents" else self.children
        ids = neighbours.get(root, ())
        page = ids[offset:offset + limit]
        return AdjacentPage(
            revision=self.summary.revision, root_id=root, nodes=[self.nodes[key] for key in page],
            edges=[_edge(key, root) if direction == "parents" else _edge(root, key) for key in page],
            total=len(ids), next_offset=offset + limit if offset + limit < len(ids) else None,
        )

    def lineage(self, root, direction, depth, node_limit, edge_limit):
        root = self.node_id(root)
        directions = ("parents", "dependents") if direction == "both" else (direction,)
        selected = {root: self.nodes[root]}
        edges = {}
        limits = set()
        remaining_depth = []
        queue = deque((mode, root, 0) for mode in directions)
        visited = {(mode, root) for mode in directions}

        while queue:
            mode, node_id, distance = queue.popleft()
            links = self.parents if mode == "parents" else self.children
            if distance == depth:
                remaining_depth.append((mode, node_id))
                continue
            for other in links.get(node_id, ()):
                relation = (other, node_id) if mode == "parents" else (node_id, other)
                if other not in selected and len(selected) == node_limit:
                    limits.add("nodes")
                    continue
                if relation not in edges and len(edges) == edge_limit:
                    limits.add("edges")
                    continue
                if relation not in edges:
                    edges[relation] = _edge(*relation)
                selected.setdefault(other, self.nodes[other])
                if (mode, other) not in visited:
                    visited.add((mode, other))
                    queue.append((mode, other, distance + 1))

        if any(((other, node_id) if mode == "parents" else (node_id, other)) not in edges
               for mode, node_id in remaining_depth
               for other in (self.parents if mode == "parents" else self.children).get(node_id, ())):
            limits.add("depth")
        return Neighbourhood(revision=self.summary.revision, root_id=root,
                             nodes=list(selected.values()), edges=list(edges.values()),
                             truncated=bool(limits), limits_reached=sorted(limits))


def routes(engine, dag, ledger, derived, lock):
    router = APIRouter(prefix="/api/dependencies", tags=["Dependency exploration"])
    instance = uuid4().hex
    cached = None
    stamp = None

    def snapshot(revision=None):
        nonlocal cached, stamp
        if engine.degraded:
            raise HTTPException(503, "Knowledge state is degraded. Reopen the project before exploring dependencies.")
        binding = ledger.get_binding()
        key = (engine.committed_revision, ledger.last_recorded_time(),
               binding.snapshot_sequence if binding else None, binding.last_snapshot_hash if binding else None,
               derived.is_pending, derived.last_error)
        if revision is not None and (stamp != key or cached is None or cached.summary.revision != revision):
            raise HTTPException(409, "Dependency snapshot changed. Reload the summary and repeat the request.")
        if cached is None or key != stamp:
            token = sha256((instance + repr(key)).encode()).hexdigest()
            cached = DependencySnapshot(token, binding, engine.current_assertions, dag.all_beliefs(), derived)
            stamp = key
        return cached

    @router.get("/summary")
    def summary() -> Summary:
        with lock:
            return snapshot().summary

    @router.get("/inventory")
    def inventory(
        q: str = Query("", max_length=240), kind: Literal["all", "belief", "evidence"] = "all",
        status: Literal["CURRENT", "STALE", "INVALIDATED", "PENDING"] | None = None,
        offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100),
        revision: str | None = Query(None, max_length=64),
    ) -> Inventory:
        with lock:
            return snapshot(revision).inventory(q, kind, status, offset, limit)

    @router.get("/lineage")
    def lineage(
        node_id: str = Query(min_length=1, max_length=2000),
        direction: Literal["parents", "dependents", "both"] = "both",
        depth: int = Query(1, ge=1, le=6), node_limit: int = Query(48, ge=1, le=120),
        edge_limit: int = Query(96, ge=1, le=250), revision: str | None = Query(None, max_length=64),
    ) -> Neighbourhood:
        with lock:
            return snapshot(revision).lineage(node_id, direction, depth, node_limit, edge_limit)

    @router.get("/adjacent")
    def adjacent(
        node_id: str = Query(min_length=1, max_length=2000),
        direction: Literal["parents", "dependents"] = "dependents",
        offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100),
        revision: str | None = Query(None, max_length=64),
    ) -> AdjacentPage:
        with lock:
            return snapshot(revision).adjacent(node_id, direction, offset, limit)

    return router

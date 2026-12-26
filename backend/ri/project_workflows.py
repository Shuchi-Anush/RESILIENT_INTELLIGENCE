"""Exploratory cross-project graph comparison and opt-in debounced change watcher."""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from threading import Event, Lock, Thread
from time import monotonic
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ri.graphify_product import GraphifyProductError, GraphSnapshot
from ri.project_store import StartOperation

_MAX_MERGE_NODES = 10_000


class MergePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_ids: list[str] = Field(min_length=2, max_length=4)


class MergedProjectMeta(BaseModel):
    project_id: str
    project_name: str
    snapshot_sequence: int
    graph_sha256: str
    node_count: int
    edge_count: int


class CrossRepoCallPreview(BaseModel):
    source_project: str
    target_project: str
    source_label: str
    target_label: str
    relation: str


class MergePreviewResponse(BaseModel):
    authoritative: Literal[False] = False
    representation: Literal["exploratory_cross_repo_preview"] = "exploratory_cross_repo_preview"
    caveat: str
    projects: list[MergedProjectMeta]
    merged_nodes: int
    merged_edges: int
    shared_external_symbols: list[str]
    cross_repo_calls: int
    cross_repo_call_samples: list[CrossRepoCallPreview]


class WatchStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_reconcile: bool = False
    debounce_seconds: int = Field(default=5, ge=2, le=30)


class WatchStatus(BaseModel):
    project_id: str
    enabled: bool
    auto_reconcile: bool
    debounce_seconds: int
    state: Literal["stopped", "watching", "debouncing", "refreshing", "error"]
    pending_changes: dict[str, list[str]]
    last_checked_at: str | None = None
    last_triggered_operation_id: str | None = None
    last_error: str | None = None
    caveat: str


@dataclass
class _WatchSlot:
    enabled: bool = False
    auto_reconcile: bool = False
    debounce_seconds: int = 5
    state: Literal["stopped", "watching", "debouncing", "refreshing", "error"] = "stopped"
    pending_changes: dict[str, list[str]] = field(default_factory=lambda: {"added": [], "modified": [], "removed": []})
    last_signature: str | None = None
    changed_since: float | None = None
    last_checked_at: str | None = None
    last_triggered_operation_id: str | None = None
    last_error: str | None = None
    stop_event: Event = field(default_factory=Event)
    thread: Thread | None = None


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _preview_merge(store, project_ids: list[str]) -> MergePreviewResponse:
    if len(set(project_ids)) != len(project_ids):
        raise HTTPException(422, "Select distinct projects for cross-repository comparison")

    import networkx as nx
    from networkx.readwrite import json_graph as _jg
    from graphify.build import prefix_graph_for_global
    from graphify.cross_repo_calls import link_cross_repo_member_calls
    from graphify.paths import restore_arc_direction

    merged = nx.Graph()
    meta_rows: list[MergedProjectMeta] = []
    project_names: dict[str, str] = {}
    ext_by_proj: dict[str, set[str]] = {}
    external_map: dict[str, str] = {}

    for pid in project_ids:
        proj = store.get(pid)
        if not proj.indexed or store.active(pid):
            raise HTTPException(409, f"Project '{proj.name}' must be indexed and idle before merge preview")
        app = store.get_app(pid)
        with app.state.operation_lock:
            try:
                snapshot = GraphSnapshot.load(app.state.ledger.get_binding(), clustered=True)
            except GraphifyProductError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            data = json.loads(snapshot.raw)
        if "links" not in data and "edges" in data:
            data = dict(data, links=data["edges"])
        data = restore_arc_direction(data)
        try:
            src_g = _jg.node_link_graph(data, edges="links")
        except TypeError:
            src_g = _jg.node_link_graph(data)
        if merged.number_of_nodes() + src_g.number_of_nodes() > _MAX_MERGE_NODES:
            raise HTTPException(413, "Combined project nodes exceed exploratory merge preview bound (10,000)")

        tag = f"p_{pid}"
        project_names[tag] = proj.name
        ext_by_proj[pid] = set()
        prefixed = prefix_graph_for_global(src_g, tag)
        remap: dict[str, str] = {}
        for nid, ndata in prefixed.nodes(data=True):
            ndata["ri_project_id"] = pid
            ndata["ri_project_name"] = proj.name
            lbl = str(ndata.get("label") or "")
            if not ndata.get("source_file") and lbl:
                ext_by_proj[pid].add(lbl)
                if lbl in external_map:
                    remap[nid] = external_map[lbl]
                else:
                    external_map[lbl] = nid
        for nid, ndata in prefixed.nodes(data=True):
            if nid not in remap:
                merged.add_node(nid, **ndata)
        for u, v, edata in prefixed.edges(data=True):
            uu = remap.get(u, u)
            vv = remap.get(v, v)
            clean_edata = dict(edata)
            for key in ("_src", "_tgt"):
                if clean_edata.get(key) in remap:
                    clean_edata[key] = remap[clean_edata[key]]
            clean_edata.setdefault("ri_project_id", pid)
            if uu != vv:
                merged.add_edge(uu, vv, **clean_edata)
        meta_rows.append(
            MergedProjectMeta(
                project_id=pid,
                project_name=proj.name,
                snapshot_sequence=snapshot.identity.snapshot_sequence,
                graph_sha256=snapshot.identity.graph_sha256,
                node_count=src_g.number_of_nodes(),
                edge_count=src_g.number_of_edges(),
            )
        )

    cross_calls = link_cross_repo_member_calls(merged)
    shared_ext: set[str] = set()
    ext_sets = list(ext_by_proj.values())
    for i in range(len(ext_sets)):
        for j in range(i + 1, len(ext_sets)):
            shared_ext |= ext_sets[i] & ext_sets[j]

    samples: list[CrossRepoCallPreview] = []
    for u, v, edata in merged.edges(data=True):
        du = merged.nodes[u]
        dv = merged.nodes[v]
        pu = du.get("ri_project_name")
        pv = dv.get("ri_project_name")
        if pu and pv and pu != pv:
            samples.append(
                CrossRepoCallPreview(
                    source_project=str(pu),
                    target_project=str(pv),
                    source_label=str(du.get("label") or u),
                    target_label=str(dv.get("label") or v),
                    relation=str(edata.get("relation") or "references"),
                )
            )
            if len(samples) >= 60:
                break

    return MergePreviewResponse(
        caveat=(
            "Exploratory in-memory Graphify global merge preserves project IDs per node and collapses shared "
            "external stubs; pinned global merge simplifies parallel edges and does not write to RI ledgers."
        ),
        projects=meta_rows,
        merged_nodes=merged.number_of_nodes(),
        merged_edges=merged.number_of_edges(),
        shared_external_symbols=sorted(shared_ext)[:40],
        cross_repo_calls=cross_calls,
        cross_repo_call_samples=samples,
    )


class _WatchManager:
    def __init__(self, store):
        self.store = store
        self.lock = Lock()
        self.slots: dict[str, _WatchSlot] = {}

    def _status_unlocked(self, project_id: str, slot: _WatchSlot) -> WatchStatus:
        return WatchStatus(
            project_id=project_id,
            enabled=slot.enabled,
            auto_reconcile=slot.auto_reconcile,
            debounce_seconds=slot.debounce_seconds,
            state=slot.state,
            pending_changes=dict(slot.pending_changes),
            last_checked_at=slot.last_checked_at,
            last_triggered_operation_id=slot.last_triggered_operation_id,
            last_error=slot.last_error,
            caveat=(
                "Opt-in polling watcher uses project change detection to debounce refreshes without launching "
                "native Windows watchdog/NumPy hooks automatically."
            ),
        )

    def get(self, project_id: str) -> WatchStatus:
        self.store.get(project_id)
        with self.lock:
            slot = self.slots.setdefault(project_id, _WatchSlot())
            return self._status_unlocked(project_id, slot)

    def start(self, project_id: str, req: WatchStartRequest) -> WatchStatus:
        proj = self.store.get(project_id)
        if not proj.indexed:
            raise HTTPException(409, "Index the project before enabling managed watch mode")
        with self.lock:
            slot = self.slots.get(project_id)
            if slot and slot.enabled and slot.thread and slot.thread.is_alive():
                slot.auto_reconcile = req.auto_reconcile
                slot.debounce_seconds = req.debounce_seconds
                return self._status_unlocked(project_id, slot)
            new_slot = _WatchSlot(
                enabled=True,
                auto_reconcile=req.auto_reconcile,
                debounce_seconds=req.debounce_seconds,
                state="watching",
            )
            self.slots[project_id] = new_slot
            t = Thread(target=self._loop, args=(project_id, new_slot), daemon=True, name=f"ri-watch-{project_id}")
            new_slot.thread = t
            t.start()
            return self._status_unlocked(project_id, new_slot)

    def stop(self, project_id: str) -> WatchStatus:
        self.store.get(project_id)
        with self.lock:
            slot = self.slots.get(project_id)
            if slot is None:
                slot = _WatchSlot()
                self.slots[project_id] = slot
            slot.enabled = False
            slot.state = "stopped"
            slot.stop_event.set()
            thread = slot.thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)
        with self.lock:
            return self._status_unlocked(project_id, self.slots[project_id])

    def close(self):
        with self.lock:
            entries = list(self.slots.values())
            for slot in entries:
                slot.enabled = False
                slot.state = "stopped"
                slot.stop_event.set()
        for slot in entries:
            if slot.thread and slot.thread.is_alive():
                slot.thread.join(timeout=3.0)

    def _loop(self, project_id: str, slot: _WatchSlot):
        while not slot.stop_event.wait(timeout=2.0):
            try:
                if self.store.active(project_id):
                    with self.lock:
                        slot.state = "refreshing"
                        slot.last_checked_at = _iso_now()
                    continue
                delta, inventory = self.store.change_inventory(project_id)
                sig = json.dumps([delta, inventory], sort_keys=True)
                has_delta = any(delta.values())
                now = monotonic()
                trigger = False
                with self.lock:
                    slot.last_checked_at = _iso_now()
                    slot.last_error = None
                    slot.pending_changes = delta
                    if not has_delta:
                        slot.last_signature = None
                        slot.changed_since = None
                        slot.state = "watching"
                    else:
                        if sig != slot.last_signature:
                            slot.last_signature = sig
                            slot.changed_since = now
                            slot.state = "debouncing"
                        elif (
                            slot.auto_reconcile
                            and slot.changed_since is not None
                            and (now - slot.changed_since) >= slot.debounce_seconds
                        ):
                            trigger = True
                            slot.state = "refreshing"
                            slot.changed_since = None
                if trigger:
                    op = self.store.start(project_id, StartOperation(kind="refresh"))
                    with self.lock:
                        slot.last_triggered_operation_id = op.id
            except Exception as exc:
                with self.lock:
                    slot.state = "error"
                    slot.last_error = str(exc)[:300]
                    slot.last_checked_at = _iso_now()


def routes(store) -> APIRouter:
    watches = _WatchManager(store)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            watches.close()

    router = APIRouter(prefix="/api/projects", tags=["Exploratory project workflows"], lifespan=lifespan)

    @router.post("/merge-preview")
    def merge_preview(request: MergePreviewRequest) -> MergePreviewResponse:
        return _preview_merge(store, request.project_ids)

    @router.get("/{project_id}/watch")
    def watch_status(project_id: str) -> WatchStatus:
        return watches.get(project_id)

    @router.post("/{project_id}/watch/start")
    def watch_start(project_id: str, request: WatchStartRequest) -> WatchStatus:
        return watches.start(project_id, request)

    @router.post("/{project_id}/watch/stop")
    def watch_stop(project_id: str) -> WatchStatus:
        return watches.stop(project_id)

    return router

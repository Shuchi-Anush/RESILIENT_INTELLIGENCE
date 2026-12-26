"""Transport-independent reads over a single, locked, committed project snapshot."""
from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ri import __version__
from ri.app import _assertion_to_model, _belief_to_model
from ri.graphify_product import QueryRequest, _regular, architecture, query, Operation
from ri.project_knowledge import _current_presentation
from ri.research_receipts import readback
from ri.live_pipeline import EXPECTED_GRAPHIFY_VERSION


STEPS = [
    ("import", "Choose a repository", "Register a directory under an allowed source root."),
    ("index", "Index the source", "Run Index and wait for a successful operation."),
    ("report", "Read the architecture", "Read the report before following a relationship."),
    ("explore", "Investigate relationships", "Find a symbol and inspect its callers or callees."),
    ("ask", "Ask with sources", "Check a cited line and try a missing symbol."),
    ("evidence", "Trace a belief", "Inspect an assertion and its dependent beliefs."),
    ("change", "Review a change", "Edit the original file, save and inspect changes."),
    ("refresh", "Revalidate", "Refresh and compare affected and preserved knowledge."),
    ("history", "Review history", "Inspect versions and export the bound view."),
]


class Bound(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_sequence: int = Field(ge=1)


class Progress(Bound):
    step: Literal["report", "explore", "ask", "evidence", "change", "history"]


class Context(Bound):
    kind: Literal["report", "architecture", "query", "evidence", "summary", "research"]
    query: QueryRequest | None = None
    evidence_id: str | None = Field(default=None, min_length=1, max_length=2048)

    @model_validator(mode="after")
    def validate_fields(self):
        if (self.query is not None) != (self.kind == "query") or (
                self.evidence_id is not None) != (self.kind == "evidence"):
            raise ValueError("Supply only the fields required for this context kind")
        return self


def _check(snapshot, expected):
    if (expected.snapshot_hash, expected.snapshot_sequence) != (
            snapshot.identity.snapshot_hash, snapshot.identity.snapshot_sequence):
        raise HTTPException(409, {"code": "snapshot_changed", "message": "Reload the project guide."})


def _freshness(store, project_id):
    try:
        return "changed" if any(store.changes(project_id).values()) else "current"
    except (ValueError, OSError):
        return "unknown"


def _health(state):
    return ("degraded" if state.engine.degraded or state.derived_engine.last_error else
            "pending" if state.derived_engine.is_pending else "ready")


def guide(store, project_id):
    project = store.get(project_id)
    active = store.active(project_id)
    identity = None
    health = freshness = "busy" if active else "unindexed"
    completed = {"import"}
    if project.indexed and not active:
        with _current_presentation(store, project_id, clustered=False) as snapshot:
            identity = snapshot.identity
            health = _health(store.get_app(project_id).state)
            freshness = _freshness(store, project_id)
            completed.add("index")
            with store.lock:
                completed.update(row[0] for row in store.db.execute(
                    "SELECT step FROM walkthrough WHERE project_id=?", (project_id,)))
                if store.db.execute("SELECT 1 FROM operations WHERE project_id=? AND kind='refresh' "
                                    "AND state='succeeded'", (project_id,)).fetchone():
                    completed.add("refresh")
    return dict(version=1, project_id=project_id, indexed=project.indexed, operation=project.operation.model_dump(exclude={"result"}) if project.operation else None,
                snapshot=identity, freshness=freshness, health=health,
                completed=[key for key, *_ in STEPS if key in completed],
                next_step=next((key for key, *_ in STEPS if key not in completed), None))


def context(store, project_id, request):
    clustered = request.kind in {"report", "architecture"}
    with _current_presentation(store, project_id, clustered=clustered,
                               require_current=request.kind in {"query", "architecture", "report"}) as snapshot:
        _check(snapshot, request)
        state = store.get_app(project_id).state
        if _health(state) != "ready":
            raise HTTPException(409, {"code": "revalidation_pending"})
        if request.kind == "research":
            freshness = _freshness(store, project_id)
            return dict(version=1, project_id=project_id, snapshot=snapshot.identity, kind="research",
                        freshness=freshness, data=readback(store, project_id, state, freshness))
        if request.kind == "report":
            file = _regular(snapshot.root / "graphify-presentation/graphify-out/GRAPH_REPORT.md", 4194304)
            content = file.read_bytes()
            data = dict(markdown=content.decode("utf-8"), sha256=sha256(content).hexdigest())
        elif request.kind == "architecture":
            data = architecture(snapshot, None)
        elif request.kind == "query":
            data = query(snapshot, request.query)
        elif request.kind == "evidence":
            assertion = state.engine.current_assertions.get(request.evidence_id)
            if assertion is None:
                raise HTTPException(404, {"code": "evidence_not_found"})
            direct = state.dag.beliefs_depending_on(request.evidence_id)
            ids = {belief.belief_id for belief in direct}
            transitive = state.dag.transitive_dependent_beliefs(ids)
            data = dict(assertion=_assertion_to_model(assertion),
                        direct=[_belief_to_model(b) for b in direct],
                        transitive=[_belief_to_model(b) for b in transitive if b.belief_id not in ids])
        else:
            data = dict(assertions=len(state.engine.current_assertions), beliefs=state.dag.stats(),
                        structural_nodes=snapshot.node_count)
        return dict(version=1, project_id=project_id, snapshot=snapshot.identity, kind=request.kind,
                    freshness=_freshness(store, project_id), data=data)


def routes(store):
    router = APIRouter(prefix="/api/projects", tags=["RI v1"])

    @router.get("/v1/capabilities")
    def capabilities():
        return dict(version=1, product_version=__version__, graphify_version=EXPECTED_GRAPHIFY_VERSION,
                    steps=[dict(id=k, title=t, action=a) for k, t, a in STEPS],
                    permissions=dict(local_only=True, import_enabled=bool(store.import_roots),
                                     mcp="project-scoped read only", progress="local project"),
                    commands=[op.value for op in Operation])

    @router.get("/{project_id}/v1/guide")
    def read_guide(project_id: str):
        return guide(store, project_id)

    @router.get("/{project_id}/v1/research")
    def research(project_id: str):
        with _current_presentation(store, project_id, clustered=False) as snapshot:
            state = store.get_app(project_id).state
            if _health(state) != "ready":
                raise HTTPException(409, {"code": "revalidation_pending"})
            freshness = _freshness(store, project_id)
            return dict(version=1, project_id=project_id, snapshot=snapshot.identity, freshness=freshness,
                        **readback(store, project_id, state, freshness))

    @router.post("/{project_id}/v1/context")
    def read_context(project_id: str, request: Context):
        return context(store, project_id, request)

    @router.post("/{project_id}/v1/progress")
    def progress(project_id: str, request: Progress):
        with _current_presentation(store, project_id, clustered=False) as snapshot:
            _check(snapshot, request)
            if request.step == "change" and _freshness(store, project_id) != "changed":
                raise HTTPException(409, {"code": "no_changes"})
            with store.lock, store.db:
                store.db.execute("INSERT OR REPLACE INTO walkthrough VALUES(?,?,?,?)",
                                 (project_id, request.step, request.snapshot_sequence, request.snapshot_hash))
        return guide(store, project_id)

    @router.get("/{project_id}/v1/graph")
    def download_graph(project_id: str, snapshot_hash: str, snapshot_sequence: int):
        with _current_presentation(store, project_id, clustered=False) as snapshot:
            if (snapshot_hash, snapshot_sequence) != (snapshot.identity.snapshot_hash, snapshot.identity.snapshot_sequence):
                raise HTTPException(409, {"code": "snapshot_changed"})
            return Response(snapshot.raw, media_type="application/json", headers={
                "Content-Disposition": f'attachment; filename="{project_id}-{snapshot_sequence}-graph.json"',
                "Cache-Control": "no-store", "X-RI-Graph-SHA256": snapshot.identity.graph_sha256,
                "X-RI-Snapshot": snapshot_hash, "X-RI-Project": project_id})
    return router

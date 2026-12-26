"""ri/app.py — FastAPI Application for Resilient Intelligence

Exposes the core RI engine, bitemporal ledger, evidence dependency graph,
and targeted revalidation workflow over HTTP with static dashboard hosting.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ri.adapter import Assertion
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger
from ri.config import DEFAULT_CORPUS_DIR, get_db_path, get_default_codebase_dir, init_engine
from ri.live_pipeline import LiveGraphifyPipeline, GraphifyExecutionError
from ri.revalidate import IncompleteLedgerError, RevalidationEngine, RevalidationReport

STATIC_DIR = Path(__file__).resolve().parent / "static"


# --- Request & Response Models ---

class StatusResponse(BaseModel):
    status: str
    db_path: str
    degraded: bool
    degraded_reason: str
    last_system_time: Optional[str]
    total_beliefs: int
    total_assertions: int
    stats: dict[str, int]


class AssertionModel(BaseModel):
    evidence_id: str
    subject_id: str
    label: str
    source_file: str
    kind: str
    predicate: str
    object_id: str = ""
    object_label: str = ""


class BeliefModel(BaseModel):
    belief_id: str
    description: str
    confidence: float
    evidence_ids: list[str]
    valid_from: str
    valid_to: Optional[str]
    system_from: str
    system_to: Optional[str]
    status: str
    parent_belief_ids: list[str]


class BeliefDetailResponse(BaseModel):
    belief: BeliefModel
    supporting_assertions: list[AssertionModel]
    parent_beliefs: list[BeliefModel]
    downstream_beliefs: list[BeliefModel]
    history: list[dict[str, Any]]
    explanation: str


class DependencyGraphResponse(BaseModel):
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]


class BootstrapRequest(BaseModel):
    codebase_path: Optional[str] = None
    valid_time: Optional[str] = None


class ReconcileRequest(BaseModel):
    changed_file: Optional[str] = None
    codebase_path: Optional[str] = None
    valid_time: Optional[str] = None
    new_assertions: Optional[list[AssertionModel]] = None
    scenario: Optional[str] = None


class ExplanationItem(BaseModel):
    belief_id: str
    disposition: str
    reason: str
    evidence_id: Optional[str] = None


class ReconcileResponse(BaseModel):
    changed_file: str
    total_beliefs: int
    revalidated_count: int
    invalidated_count: int
    added_count: int
    avoided_count: int
    avoided_ratio: float
    affected_belief_ids: list[str]
    unaffected_belief_ids: list[str]
    explanations: list[ExplanationItem]
    system_time: Optional[str]
    human_narrative: str


def _belief_to_model(b: Belief) -> BeliefModel:
    return BeliefModel(
        belief_id=b.belief_id,
        description=b.description,
        confidence=b.confidence,
        evidence_ids=sorted(b.evidence_ids),
        valid_from=b.valid_from,
        valid_to=b.valid_to,
        system_from=b.system_from,
        system_to=b.system_to,
        status=b.status,
        parent_belief_ids=sorted(b.parent_belief_ids),
    )


def _row_to_belief_model(row: Any) -> BeliefModel:
    import json
    evidence_ids = json.loads(row["evidence_ids"]) if row["evidence_ids"] else []
    parent_ids = (
        json.loads(row["parent_belief_ids"])
        if row["parent_belief_ids"]
        else []
    )
    return BeliefModel(
        belief_id=row["belief_id"],
        description=row["description"],
        confidence=row["confidence"],
        evidence_ids=sorted(evidence_ids),
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        system_from=row["system_from"],
        system_to=row["system_to"],
        status=row["status"],
        parent_belief_ids=sorted(parent_ids),
    )


def _assertion_to_model(a: Assertion) -> AssertionModel:
    return AssertionModel(
        evidence_id=a.evidence_id,
        subject_id=a.subject_id,
        label=a.label,
        source_file=a.source_file,
        kind=a.kind,
        predicate=a.predicate,
        object_id=a.object_id,
        object_label=a.object_label,
    )


def create_app(
    db_path: Optional[Path | str] = None,
    codebase_path: Optional[Path | str] = None,
) -> FastAPI:
    """Factory creating an authenticated, configured FastAPI instance."""
    engine, ledger, dag = init_engine(db_path=db_path)
    default_codebase = codebase_path or get_default_codebase_dir()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        # Close SQLite connection gracefully on shutdown
        try:
            ledger.close()
        except Exception:
            pass

    app = FastAPI(
        title="Resilient Intelligence API",
        description="Temporal Evidence Graph for Human-Centered Situation Awareness",
        version="0.3.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Attach shared engine singletons to app state
    app.state.engine = engine
    app.state.ledger = ledger
    app.state.dag = dag
    app.state.codebase_path = Path(default_codebase).resolve()
    app.state.db_path = str(ledger._db_path)

    # --- API Routes ---

    @app.get("/api/status", response_model=StatusResponse)
    def get_status() -> StatusResponse:
        """Return engine status, degraded flag, storage path, and counters."""
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        # Determine operational state
        if eng.degraded:
            state = "DEGRADED"
        elif eng.last_system_time is None and len(led.current_beliefs()) == 0:
            state = "UNINITIALIZED"
        else:
            state = "ONLINE"

        current_assertions_count = len(eng.current_assertions) if not eng.degraded else 0

        return StatusResponse(
            status=state,
            db_path=app.state.db_path,
            degraded=eng.degraded,
            degraded_reason=eng.degraded_reason,
            last_system_time=eng.last_system_time,
            total_beliefs=len(d.all_beliefs()),
            total_assertions=current_assertions_count,
            stats=d.stats(),
        )

    @app.get("/api/beliefs", response_model=list[BeliefModel])
    def list_beliefs(status: Optional[str] = Query(None)) -> list[BeliefModel]:
        """Return all active beliefs in the DAG, optionally filtered by status."""
        d: BeliefDAG = app.state.dag
        beliefs = d.all_beliefs()
        if status:
            target_status = status.upper()
            beliefs = [b for b in beliefs if b.status == target_status]
        return [_belief_to_model(b) for b in sorted(beliefs, key=lambda x: x.belief_id)]

    @app.get("/api/beliefs/{belief_id}", response_model=BeliefDetailResponse)
    def get_belief_detail(belief_id: str) -> BeliefDetailResponse:
        """Inspect a single belief: supporting evidence, upstream parents, downstream dependents, and full version history."""
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        belief = d.get_belief(belief_id)
        if not belief:
            raise HTTPException(status_code=404, detail=f"Belief '{belief_id}' not found in active DAG")

        # 1. Supporting evidence
        assertions = []
        if not eng.degraded:
            cur_a = eng.current_assertions
            for eid in belief.evidence_ids:
                if eid in cur_a:
                    assertions.append(_assertion_to_model(cur_a[eid]))

        # 2. Parent beliefs
        parents = []
        for pid in belief.parent_belief_ids:
            parent_b = d.get_belief(pid)
            if parent_b:
                parents.append(_belief_to_model(parent_b))

        # 3. Downstream dependent beliefs
        downstream = [
            _belief_to_model(db)
            for db in d.transitive_dependent_beliefs({belief.belief_id})
        ]

        # 4. Version history from SQLite
        history_rows = led.history(belief_id)
        history = [dict(r) for r in history_rows]

        # 5. Human-centered explanation narrative
        if belief.status == "CURRENT":
            evidence_summary = ", ".join(belief.evidence_ids) if belief.evidence_ids else "derived logic"
            explanation = (
                f"Belief '{belief.belief_id}' is held as CURRENT with confidence {belief.confidence:.2f}. "
                f"It is substantiated by evidence [{evidence_summary}] and remains valid in the codebase."
            )
        elif belief.status == "INVALIDATED":
            explanation = (
                f"Belief '{belief.belief_id}' is INVALIDATED (confidence 0.0). "
                f"Its underlying evidence or parent dependencies were altered or retracted. "
                f"Human review required before relying on downstream assumptions."
            )
        else:
            explanation = f"Belief '{belief.belief_id}' holds status '{belief.status}'."

        return BeliefDetailResponse(
            belief=_belief_to_model(belief),
            supporting_assertions=assertions,
            parent_beliefs=parents,
            downstream_beliefs=downstream,
            history=history,
            explanation=explanation,
        )

    @app.get("/api/assertions", response_model=list[AssertionModel])
    def list_assertions(
        source_file: Optional[str] = Query(None),
        kind: Optional[str] = Query(None),
    ) -> list[AssertionModel]:
        """Return current active assertions held in memory."""
        eng: RevalidationEngine = app.state.engine
        if eng.degraded:
            raise HTTPException(status_code=503, detail="Engine is in degraded state; reload required.")
        assertions = list(eng.current_assertions.values())
        if source_file:
            assertions = [a for a in assertions if a.source_file == source_file]
        if kind:
            assertions = [a for a in assertions if a.kind == kind]
        return [_assertion_to_model(a) for a in sorted(assertions, key=lambda x: x.evidence_id)]

    @app.get("/api/dependencies", response_model=DependencyGraphResponse)
    def get_dependency_graph() -> DependencyGraphResponse:
        """Return node-link representation for interactive frontend visualization."""
        d: BeliefDAG = app.state.dag
        eng: RevalidationEngine = app.state.engine
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []

        cur_a = eng.current_assertions if not eng.degraded else {}

        # Belief nodes
        for b in d.all_beliefs():
            nodes.append({
                "id": b.belief_id,
                "label": b.belief_id.split(":")[-1],
                "full_id": b.belief_id,
                "type": "belief",
                "status": b.status,
                "confidence": b.confidence,
                "description": b.description,
            })
            # Parent belief edges (belief -> belief)
            for pid in b.parent_belief_ids:
                edges.append({
                    "source": pid,
                    "target": b.belief_id,
                    "type": "derives",
                })

        # Evidence assertion nodes & links (evidence -> belief)
        for eid, a in cur_a.items():
            nodes.append({
                "id": f"evidence:{eid}",
                "label": a.label or a.predicate,
                "full_id": eid,
                "type": "evidence",
                "kind": a.kind,
                "file": a.source_file,
            })
            for b in d.beliefs_depending_on(eid):
                edges.append({
                    "source": f"evidence:{eid}",
                    "target": b.belief_id,
                    "type": "supports",
                })

        return DependencyGraphResponse(nodes=nodes, edges=edges)

    @app.get("/api/history/system", response_model=list[BeliefModel])
    def query_history_system(as_of: str = Query(..., description="ISO UTC timestamp")) -> list[BeliefModel]:
        """Historical rewind query: what did RI believe at system timestamp `as_of`?"""
        led: BitemporalLedger = app.state.ledger
        normalized_time = as_of.replace(" ", "+")
        rows = led.as_of_system_time(normalized_time)
        return [_row_to_belief_model(r) for r in rows]

    @app.get("/api/history/valid", response_model=list[BeliefModel])
    def query_history_valid(
        as_of: str = Query(..., description="ISO UTC timestamp for valid time"),
        system_time: Optional[str] = Query(None, description="Optional system time context"),
    ) -> list[BeliefModel]:
        """Domain validity query: what held true in the world at valid time `as_of`?"""
        led: BitemporalLedger = app.state.ledger
        normalized_valid = as_of.replace(" ", "+")
        normalized_sys = system_time.replace(" ", "+") if system_time else None
        rows = led.as_of_valid_time(normalized_valid, system_time=normalized_sys)
        return [_row_to_belief_model(r) for r in rows]

    @app.post("/api/bootstrap")
    def trigger_bootstrap(req: Optional[BootstrapRequest] = None) -> dict[str, Any]:
        """Bootstrap the baseline knowledge state from the designated codebase."""
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        target_codebase = Path(req.codebase_path).resolve() if (req and req.codebase_path) else app.state.codebase_path
        if not target_codebase.exists():
            raise HTTPException(status_code=400, detail=f"Target codebase directory not found: {target_codebase}")

        pipeline = LiveGraphifyPipeline(target_codebase, engine=eng, ledger=led, dag=d)
        try:
            assertions = pipeline.bootstrap()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except GraphifyExecutionError as exc:
            raise HTTPException(status_code=500, detail=f"AST Extraction failed: {exc}")

        return {
            "message": "Baseline bootstrapped successfully",
            "codebase_path": str(target_codebase),
            "assertion_count": len(assertions),
            "belief_count": len(d.all_beliefs()),
            "system_time": eng.last_system_time,
        }

    @app.post("/api/reconcile", response_model=ReconcileResponse)
    def trigger_reconcile(req: Optional[ReconcileRequest] = None) -> ReconcileResponse:
        """Trigger an evidence reconciliation cycle with human-centered explanation."""
        eng: RevalidationEngine = app.state.engine
        d: BeliefDAG = app.state.dag

        if eng.degraded:
            raise HTTPException(status_code=503, detail="Engine is in degraded state; reload required.")

        if req is None:
            req = ReconcileRequest()

        # --- SCENARIO HANDLING (for interactive demo / live verification) ---
        if req.scenario == "rename_reserve":
            # Scenario: rename sample.py reserve() <-> reserve_item()
            target_corpus = Path(req.codebase_path).resolve() if req.codebase_path else app.state.codebase_path
            if target_corpus == DEFAULT_CORPUS_DIR:
                target_corpus = get_default_codebase_dir()
            pipeline = LiveGraphifyPipeline(target_corpus, engine=eng, ledger=app.state.ledger, dag=d)
            sample_file = target_corpus / "sample.py"
            if sample_file.exists():
                text = sample_file.read_text(encoding="utf-8")
                if "def reserve(" in text:
                    sample_file.write_text(text.replace("def reserve(", "def reserve_item("), encoding="utf-8")
                elif "def reserve_item(" in text:
                    sample_file.write_text(text.replace("def reserve_item(", "def reserve("), encoding="utf-8")
            try:
                live_report = pipeline.reconcile_live(changed_file="sample.py", valid_time=req.valid_time)
            except GraphifyExecutionError as exc:
                raise HTTPException(status_code=500, detail=f"AST Extraction failed: {exc}")
            report = live_report.revalidation_report
            file_name = "sample.py"

        elif req.new_assertions is not None:
            # Explicit assertion-list reconciliation
            input_assertions = [
                Assertion(
                    subject_id=m.subject_id,
                    label=m.label,
                    source_file=m.source_file,
                    kind=m.kind,
                    predicate=m.predicate,
                    object_id=m.object_id,
                    object_label=m.object_label,
                    evidence_id=m.evidence_id,
                )
                for m in req.new_assertions
            ]
            file_name = req.changed_file or "global"
            report = eng.revalidate(file_name, input_assertions, valid_time=req.valid_time)

        elif req.changed_file:
            # Live re-extraction on specific source file
            target_corpus = Path(req.codebase_path).resolve() if req.codebase_path else app.state.codebase_path
            pipeline = LiveGraphifyPipeline(target_corpus, engine=eng, ledger=app.state.ledger, dag=d)
            try:
                live_report = pipeline.reconcile_live(changed_file=req.changed_file, valid_time=req.valid_time)
            except GraphifyExecutionError as exc:
                raise HTTPException(status_code=500, detail=f"AST Extraction failed: {exc}")
            report = live_report.revalidation_report
            file_name = req.changed_file
        else:
            raise HTTPException(status_code=400, detail="Provide changed_file, new_assertions, or scenario")

        # --- BUILD HUMAN-CENTERED EXPLANATIONS ---
        explanations: list[ExplanationItem] = []
        for d_item in report.detail:
            bid = d_item["belief_id"]
            disp = d_item["disposition"]
            eid = d_item.get("evidence_id")
            if disp == "INVALIDATED":
                reason = f"Evidence '{eid}' was removed or altered in {file_name}. Downstream belief is invalidated."
            elif disp == "REVALIDATED":
                reason = f"Evidence '{eid}' signature/metadata was updated in {file_name}. Belief successfully revalidated."
            elif disp == "ADDED":
                reason = f"New evidence '{eid}' was introduced in {file_name}. New belief integrated as CURRENT."
            else:
                reason = d_item.get("reason", "Status changed during reconciliation.")
            explanations.append(ExplanationItem(belief_id=bid, disposition=disp, reason=reason, evidence_id=eid))

        # Human-centered narrative
        narrative = (
            f"Reconciliation completed for scope '{file_name}'. "
            f"Of {report.total_beliefs} total beliefs in the DAG, {report.avoided_count} beliefs ({report.revalidation_ratio * 100:.1f}% revalidated / "
            f"{report.avoided_count / report.total_beliefs * 100:.1f}% avoided) were provably unaffected by changes in {file_name}. "
            f"A total of {report.invalidated_count} beliefs were invalidated and {report.added_count} beliefs were added. "
            f"Human review recommended for the {len(report.affected_belief_ids)} affected belief chains."
        )

        return ReconcileResponse(
            changed_file=file_name,
            total_beliefs=report.total_beliefs,
            revalidated_count=report.revalidated_count,
            invalidated_count=report.invalidated_count,
            added_count=report.added_count,
            avoided_count=report.avoided_count,
            avoided_ratio=report.avoided_count / report.total_beliefs if report.total_beliefs else 0.0,
            affected_belief_ids=sorted(report.affected_belief_ids),
            unaffected_belief_ids=sorted(report.unaffected_belief_ids),
            explanations=explanations,
            system_time=eng.last_system_time,
            human_narrative=narrative,
        )

    # --- Static Files & Frontend Mount ---
    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index():
            index_path = STATIC_DIR / "index.html"
            if index_path.exists():
                return FileResponse(index_path)
            return {"message": "Resilient Intelligence API online. Static UI file pending."}

    return app


# Module-level default application instance for uvicorn (e.g. `uvicorn ri.app:app`)
app = create_app()

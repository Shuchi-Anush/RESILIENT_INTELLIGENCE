"""ri/app.py — FastAPI Application for Resilient Intelligence

Exposes the core RI engine, bitemporal ledger, evidence dependency graph,
and targeted revalidation workflow over HTTP with corpus/contract identity enforcement.
"""
from __future__ import annotations

import json
from ri import __version__
from contextlib import asynccontextmanager
from functools import wraps
from threading import RLock
from pathlib import Path
from typing import Any, Optional, get_type_hints
from urllib.parse import quote, unquote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, TypeAdapter

from ri.adapter import Assertion
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger, validity_interval
from ri.config import get_default_codebase_dir, init_engine, local_workspace_path
from ri import dependency_view, graphify_product
from ri.graphify_incremental import IncrementalPreview, preview
from ri.projection_cache import ProjectionCache
from ri.derived_engine import DerivedBeliefEngine, DerivedRevalidationReport
from ri.derivation import DerivationRegistry, DerivationRuleId, DerivedBelief, RuleSpec
from ri.live_pipeline import (
    GraphifyExecutionError,
    compute_corpus_identity,
    LiveGraphifyPipeline,
    run_graphify_presentation_export,
)
from ri.revalidate import (
    CorpusBindingError,
    RevalidationEngine,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StatusResponse(BaseModel):
    status: str
    db_path: str
    degraded: bool
    degraded_reason: str
    last_system_time: Optional[str]
    total_beliefs: int
    total_assertions: int
    stats: dict[str, int]
    corpus_id: Optional[str] = None
    corpus_root: Optional[str] = None
    extractor_version: Optional[str] = None
    contract_version: Optional[str] = None
    derived_error: Optional[str] = None
    derived_pending: bool = False
    cache_backend: str = "disabled"


class AssertionModel(BaseModel):
    evidence_id: str
    subject_id: str
    label: str
    source_file: str
    kind: str
    predicate: str
    object_id: str = ""
    object_label: str = ""
    subject_kind: str = ""
    object_kind: str = ""
    source_locations: list[str] = Field(default_factory=list)
    confidence_tier: str = "UNSPECIFIED"
    upstream_origin: str = "unknown"
    confidence_calibrated: bool = False
    context: str = ""
    support_records: list[dict[str, Any]] = Field(default_factory=list)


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
    pending_revalidation: bool = False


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
    valid_to: Optional[str] = None


class ReconcileRequest(BaseModel):
    changed_file: Optional[str] = None
    codebase_path: Optional[str] = None
    valid_time: Optional[str] = None
    valid_to: Optional[str] = None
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
    provenance_updated_count: int = 0
    corpus_id: Optional[str] = None
    derived: Optional[dict[str, Any]] = None
    pipeline_timings_ms: Optional[dict[str, Optional[float]]] = None


def _belief_to_model(b: Belief, pending: bool = False) -> BeliefModel:
    return BeliefModel(
        belief_id=b.belief_id,
        description=b.description,
        confidence=b.confidence,
        evidence_ids=sorted(b.evidence_ids),
        valid_from=b.valid_from,
        valid_to=b.valid_to,
        system_from=b.system_from,
        system_to=b.system_to,
        status="STALE" if pending and b.status == "CURRENT" else b.status,
        pending_revalidation=pending,
        parent_belief_ids=sorted(b.parent_belief_ids),
    )


def _row_to_belief_model(row: Any) -> BeliefModel:
    evidence_ids = json.loads(row["evidence_ids"]) if row["evidence_ids"] else []
    parent_ids = json.loads(row["parent_belief_ids"]) if row["parent_belief_ids"] else []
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
        subject_kind=a.subject_kind,
        object_kind=a.object_kind,
        source_locations=list(a.source_locations),
        confidence_tier=a.confidence_tier,
        upstream_origin=a.upstream_origin,
        confidence_calibrated=a.confidence_calibrated,
        context=a.context,
        support_records=list(a.support_records),
    )


def create_app(
    db_path: Optional[Path | str] = None,
    codebase_path: Optional[Path | str] = None,
    *,
    projection_cache: ProjectionCache | None = None,
) -> FastAPI:
    """Factory creating a configured FastAPI instance with corpus-binding awareness."""
    engine, ledger, dag = init_engine(db_path=db_path)
    existing_binding = ledger.get_binding()

    if existing_binding is not None:
        try:
            resolved_codebase = local_workspace_path(codebase_path or existing_binding.corpus_root)
            LiveGraphifyPipeline(resolved_codebase, engine=engine, ledger=ledger, dag=dag).verify_ledger_compatibility()
        except BaseException:
            ledger.close()
            raise
    else:
        try:
            resolved_codebase = local_workspace_path(codebase_path or get_default_codebase_dir())
        except BaseException:
            ledger.close()
            raise

    registry = DerivationRegistry()
    derived_engine = DerivedBeliefEngine(engine, registry)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        try:
            ledger.close()
        except Exception:
            pass

    app = FastAPI(
        title="Resilient Intelligence API",
        description="Temporal Evidence Graph for Human-Centered Situation Awareness",
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.engine = engine
    app.state.ledger = ledger
    app.state.dag = dag
    app.state.codebase_path = resolved_codebase
    app.state.db_path = str(ledger._db_path)
    app.state.derived_engine = derived_engine
    app.state.registry = registry
    derived_engine.restore_from_ledger()
    operation = RLock()
    cache = projection_cache if projection_cache is not None else ProjectionCache.from_env()

    def serialized(handler):
        @wraps(handler)
        def call(*args, **kwargs):
            with operation:
                return handler(*args, **kwargs)
        return call

    def cached(name):
        def decorate(handler):
            response = TypeAdapter(get_type_hints(handler)["return"])

            @wraps(handler)
            def call(*args, **kwargs):
                with operation:
                    request = kwargs["request"]
                    params = {key: value for key, value in kwargs.items() if key != "request"}
                    if name == "belief_detail":
                        params["belief_id"] = decode_path_id(request, params["belief_id"], b"/api/beliefs/")
                    result = cache.project(
                        name, params, ledger=ledger, revision=engine.committed_revision,
                        response=response,
                        bypass=request.headers.get("X-RI-Cache-Bypass") == "1",
                        pending=derived_engine.is_pending or bool(derived_engine.last_error) or engine.degraded,
                        build=lambda: handler(*args, **kwargs),
                    )
                    if name == "status":
                        result.cache_backend = cache.mode
                    return result
            return call
        return decorate

    def project_belief(b):
        pending = derived_engine.is_pending and derived_engine.has_derived_belief(b.belief_id)
        return _belief_to_model(b, pending)

    def corpus_path(value):
        try:
            return local_workspace_path(value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def decode_path_id(request: Request, fallback: str, route_prefix: bytes) -> str:
        raw_path = request.scope.get("raw_path")
        root_path = quote(request.scope.get("root_path", "").rstrip("/"), safe="/").encode("ascii")
        if raw_path:
            for prefix in (root_path + route_prefix, route_prefix):
                if raw_path.startswith(prefix):
                    return unquote(raw_path[len(prefix):])
        return fallback


    @app.get("/api/status", response_model=StatusResponse)
    @cached("status")
    def get_status(request: Request) -> StatusResponse:
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag
        binding = led.get_binding()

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
            corpus_id=binding.corpus_id if binding else None,
            corpus_root=binding.corpus_root if binding else None,
            extractor_version=binding.extractor_version if binding else None,
            contract_version=binding.contract_version if binding else None,
            derived_error=app.state.derived_engine.last_error,
            derived_pending=app.state.derived_engine.is_pending,
        )

    @app.get("/api/beliefs", response_model=list[BeliefModel])
    @app.get("/api/beliefs/", response_model=list[BeliefModel], include_in_schema=False)
    @cached("beliefs")
    def list_beliefs(request: Request, status: Optional[str] = Query(None)) -> list[BeliefModel]:
        d: BeliefDAG = app.state.dag
        beliefs = [project_belief(b) for b in sorted(d.all_beliefs(), key=lambda item: item.belief_id)]
        return [b for b in beliefs if not status or b.status == status.upper()]

    @app.get("/api/beliefs/{belief_id:path}", response_model=BeliefDetailResponse)
    @cached("belief_detail")
    def get_belief_detail(belief_id: str, request: Request) -> BeliefDetailResponse:
        # In canonical v3 percent escapes inside the stored ID are literal.
        belief_id = decode_path_id(request, belief_id, b"/api/beliefs/")
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        belief = d.get_belief(belief_id)
        if not belief:
            raise HTTPException(status_code=404, detail=f"Belief '{belief_id}' not found in active DAG")

        assertions = []
        if not eng.degraded:
            cur_a = eng.current_assertions
            for eid in belief.evidence_ids:
                if eid in cur_a:
                    assertions.append(_assertion_to_model(cur_a[eid]))

        parents = []
        for pid in belief.parent_belief_ids:
            parent_b = d.get_belief(pid)
            if parent_b:
                parents.append(project_belief(parent_b))

        downstream = [
            project_belief(db)
            for db in d.transitive_dependent_beliefs({belief.belief_id})
        ]

        history_rows = led.history(belief_id)
        history = [dict(r) for r in history_rows]

        projected = project_belief(belief)
        if projected.pending_revalidation:
            explanation = "Derived revalidation is pending for the committed evidence snapshot."
        elif belief.status == "CURRENT":
            evidence_summary = ", ".join(belief.evidence_ids) if belief.evidence_ids else "derived logic"
            explanation = (
                f"Belief '{belief.belief_id}' is held as CURRENT (uncalibrated status weight {belief.confidence:.2f}; "
                f"ordinal indicator only, not a calibrated statistical probability). "
                f"It is substantiated by evidence [{evidence_summary}] in the committed codebase snapshot."
            )
        elif belief.status == "INVALIDATED":
            explanation = (
                f"Belief '{belief.belief_id}' is INVALIDATED (uncalibrated status weight 0.00). "
                f"Its underlying evidence or parent dependencies were altered or retracted. "
                f"Human review required before relying on downstream assumptions."
            )
        else:
            explanation = f"Belief '{belief.belief_id}' holds status '{belief.status}'."

        return BeliefDetailResponse(
            belief=projected,
            supporting_assertions=assertions,
            parent_beliefs=parents,
            downstream_beliefs=downstream,
            history=history,
            explanation=explanation,
        )

    @app.get("/api/assertions", response_model=list[AssertionModel])
    @cached("assertions")
    def list_assertions(
        request: Request,
        source_file: Optional[str] = Query(None),
        kind: Optional[str] = Query(None),
    ) -> list[AssertionModel]:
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
    @cached("dependencies")
    def get_dependency_graph(request: Request) -> DependencyGraphResponse:
        d: BeliefDAG = app.state.dag
        eng: RevalidationEngine = app.state.engine
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []

        cur_a = eng.current_assertions if not eng.degraded else {}

        for b in d.all_beliefs():
            projected = project_belief(b)
            nodes.append({
                "id": b.belief_id,
                "label": b.belief_id.split(":")[-1],
                "full_id": b.belief_id,
                "type": "belief",
                "status": projected.status,
                "pending_revalidation": projected.pending_revalidation,
                "confidence": b.confidence,
                "description": b.description,
            })
            for pid in b.parent_belief_ids:
                edges.append({
                    "source": pid,
                    "target": b.belief_id,
                    "type": "derives",
                })

        for eid, a in cur_a.items():
            records = list(getattr(a, "support_records", ()) or ())
            distinct_sources = {
                str(sr.get("source_file"))
                for sr in records
                if isinstance(sr, dict) and sr.get("source_file")
            } or ({a.source_file} if a.source_file else set())
            nodes.append({
                "id": f"evidence:{eid}",
                "label": dependency_view.format_assertion_statement(a),
                "full_id": eid,
                "type": "evidence",
                "kind": a.kind,
                "predicate": a.predicate,
                "subject_id": a.subject_id,
                "subject_label": a.label,
                "object_id": a.object_id,
                "object_label": a.object_label,
                "object_kind": a.object_kind,
                "file": a.source_file,
                "source_locations": list(a.source_locations),
                "confidence_tier": a.confidence_tier,
                "confidence_calibrated": a.confidence_calibrated,
                "support_record_count": len(records),
                "distinct_source_count": len(distinct_sources),
            })
            for b in d.beliefs_depending_on(eid):
                edges.append({
                    "source": f"evidence:{eid}",
                    "target": b.belief_id,
                    "type": "supports",
                })

        return DependencyGraphResponse(nodes=nodes, edges=edges)

    @app.get("/api/history/system", response_model=list[BeliefModel])
    @serialized
    def query_history_system(as_of: str = Query(..., description="ISO UTC timestamp")) -> list[BeliefModel]:
        led: BitemporalLedger = app.state.ledger
        normalized_time = as_of.replace(" ", "+")
        try:
            rows = led.as_of_system_time(normalized_time)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return [_row_to_belief_model(r) for r in rows]

    @app.get("/api/history/valid", response_model=list[BeliefModel])
    @serialized
    def query_history_valid(
        as_of: str = Query(..., description="ISO UTC timestamp for valid time"),
        system_time: Optional[str] = Query(None, description="Optional system time context"),
    ) -> list[BeliefModel]:
        led: BitemporalLedger = app.state.ledger
        normalized_valid = as_of.replace(" ", "+")
        normalized_sys = system_time.replace(" ", "+") if system_time else None
        try:
            rows = led.as_of_valid_time(normalized_valid, system_time=normalized_sys)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return [_row_to_belief_model(r) for r in rows]

    @app.post("/api/bootstrap")
    @serialized
    def trigger_bootstrap(req: Optional[BootstrapRequest] = None) -> dict[str, Any]:
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        target_codebase = (
            corpus_path(req.codebase_path)
            if (req and req.codebase_path)
            else app.state.codebase_path
        )
        if not target_codebase.is_dir():
            raise HTTPException(
                status_code=400,
                detail=f"Target codebase directory not found: {target_codebase}",
            )

        pipeline = LiveGraphifyPipeline(target_codebase, engine=eng, ledger=led, dag=d)
        try:
            request = req or BootstrapRequest()
            validity_interval(request.valid_time, request.valid_to)
            assertions = pipeline.bootstrap(valid_time=request.valid_time, valid_to=request.valid_to)
            derived_count = app.state.derived_engine.bootstrap_derived()
        except GraphifyExecutionError as exc:
            raise HTTPException(status_code=500, detail=f"AST Extraction failed: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        app.state.codebase_path = target_codebase
        binding = led.get_binding()

        return {
            "message": "Baseline bootstrapped successfully",
            "codebase_path": str(target_codebase),
            "corpus_id": binding.corpus_id if binding else None,
            "extractor_version": binding.extractor_version if binding else None,
            "contract_version": binding.contract_version if binding else None,
            "assertion_count": len(assertions),
            "belief_count": len(d.all_beliefs()),
            "derived_belief_count": derived_count,
            "system_time": eng.last_system_time,
        }

    @app.post("/api/reconcile", response_model=ReconcileResponse)
    @serialized
    def trigger_reconcile(req: Optional[ReconcileRequest] = None) -> ReconcileResponse:
        eng: RevalidationEngine = app.state.engine
        led: BitemporalLedger = app.state.ledger
        d: BeliefDAG = app.state.dag

        if eng.degraded:
            raise HTTPException(status_code=503, detail="Engine is in degraded state; reload required.")

        if req is None:
            req = ReconcileRequest()

        binding = led.get_binding()

        default_corpus = Path(binding.corpus_root) if binding else app.state.codebase_path
        target_corpus = corpus_path(req.codebase_path) if req.codebase_path else default_corpus
        pipeline = LiveGraphifyPipeline(target_corpus, engine=eng, ledger=led, dag=d)
        file_name = req.changed_file or "global"
        live = None
        try:
            validity_interval(req.valid_time, req.valid_to)
            explicit = req.new_assertions is not None
            live_requested = req.changed_file is not None or req.codebase_path is not None
            rename_demo = req.scenario == "rename_reserve"
            if not (explicit or live_requested or rename_demo):
                raise HTTPException(status_code=400, detail="Provide changed_file, new_assertions, or scenario")
            expected = pipeline.verify_ledger_compatibility() if binding or rename_demo else None
            if explicit and binding is None and req.codebase_path and target_corpus != app.state.codebase_path:
                raise CorpusBindingError("Explicit assertions cannot change the application corpus")
            if app.state.derived_engine.is_pending:
                app.state.derived_engine.recover_pending()
            if rename_demo:
                sample = corpus_path(target_corpus / "sample.py")
                if sample.resolve().parent != target_corpus.resolve() or (sample.exists() and sample.stat().st_nlink != 1):
                    raise ValueError("The demo sample must be a regular file within the bound corpus")
                if sample.is_file():
                    text = sample.read_text(encoding="utf-8")
                    if "def reserve(" in text:
                        sample.write_text(text.replace("def reserve(", "def reserve_item("), encoding="utf-8")
                    elif "def reserve_item(" in text:
                        sample.write_text(text.replace("def reserve_item(", "def reserve("), encoding="utf-8")
                live = pipeline.reconcile_live(
                    changed_file="sample.py", valid_time=req.valid_time, valid_to=req.valid_to,
                )
                report = live.revalidation_report
                file_name = "sample.py"
            elif explicit:
                assertions = [
                    Assertion(**m.model_dump(exclude={"source_locations", "support_records"}),
                              source_locations=tuple(m.source_locations), support_records=tuple(m.support_records))
                    for m in req.new_assertions
                ]
                report = eng.reconcile_evidence(
                    assertions, changed_file=req.changed_file, valid_time=req.valid_time,
                    valid_to=req.valid_to, expected_binding=expected,
                )
            else:
                live = pipeline.reconcile_live(
                    changed_file=req.changed_file, valid_time=req.valid_time, valid_to=req.valid_to,
                )
                report = live.revalidation_report

            de: DerivedBeliefEngine = app.state.derived_engine
            vf, vt = validity_interval(req.valid_time, req.valid_to)
            derived_report = de.evaluate_derived(report, valid_from=vf, valid_to=vt)
            pipeline_timings = live.metadata["stage_timings_ms"] if live else None
            if pipeline_timings:
                derived_report.metrics.source_extract_ms = pipeline_timings["graphify_extract_ms"]
                derived_report.metrics.canonicalize_ms = pipeline_timings["adapter_normalize_ms"]
        except GraphifyExecutionError as exc:
            raise HTTPException(status_code=500, detail=f"AST Extraction failed: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        explanations: list[ExplanationItem] = []
        for d_item in report.detail:
            bid = d_item["belief_id"]
            disp = d_item["disposition"]
            eid = d_item.get("evidence_id")
            reason = d_item["reason"]
            explanations.append(ExplanationItem(belief_id=bid, disposition=disp, reason=reason, evidence_id=eid))

        avoided_ratio = report.avoided_count / report.total_beliefs if report.total_beliefs else 0.0
        narrative = (
            f"Reconciliation completed for scope '{file_name}'. "
            f"Of {report.total_beliefs} total beliefs in the DAG, {report.avoided_count} beliefs ({report.revalidation_ratio * 100:.1f}% revalidated / "
            f"{avoided_ratio * 100:.1f}% avoided) were provably unaffected by changes in {file_name}. "
            f"A total of {report.invalidated_count} beliefs were invalidated and {report.added_count} beliefs were added. "
            f"Human review recommended for the {len(report.affected_belief_ids)} affected belief chains."
        )

        updated_binding = led.get_binding()
        return ReconcileResponse(
            changed_file=file_name,
            total_beliefs=report.total_beliefs,
            revalidated_count=report.revalidated_count,
            invalidated_count=report.invalidated_count,
            added_count=report.added_count,
            avoided_count=report.avoided_count,
            avoided_ratio=avoided_ratio,
            affected_belief_ids=sorted(report.affected_belief_ids),
            unaffected_belief_ids=sorted(report.unaffected_belief_ids),
            explanations=explanations,
            system_time=eng.last_system_time,
            human_narrative=narrative,
            provenance_updated_count=report.provenance_updated_count,
            corpus_id=updated_binding.corpus_id if updated_binding else None,
            derived=derived_report.to_dict(),
            pipeline_timings_ms=pipeline_timings,
        )

    # ── Derived-belief endpoints ──────────────────────────────────────────────

    @app.get("/api/derived", response_model=list[dict])
    @serialized
    def list_derived_beliefs(status: Optional[str] = Query(None)) -> list[dict]:
        """List all current derived beliefs and their evaluation state."""
        de: DerivedBeliefEngine = app.state.derived_engine
        beliefs = list(de.derived_beliefs.values())
        pending = de.is_pending
        if status:
            beliefs = [b for b in beliefs if b.storage_status == status.upper()
                       and not (pending and b.storage_status == "CURRENT")]
        return [
            {
                "belief_id": b.belief_id,
                "pending_revalidation": pending,
                "rule_id": b.rule_id,
                "research_state": b.research_state,
                "storage_status": b.storage_status,
                "confidence": b.confidence,
                "conflict_flag": b.conflict_flag,
                "evidence_ids": sorted(b.evidence_ids),
                "active_supports": sorted(b.active_supports),
                "parent_belief_ids": sorted(b.parent_belief_ids),
                "explanation": b.explanation,
                "version": b.version,
            }
            for b in sorted(beliefs, key=lambda x: x.belief_id)
        ]

    @app.get("/api/derived/{belief_id:path}", response_model=dict)
    @serialized
    def get_derived_belief(belief_id: str, request: Request) -> dict:
        """Get a single derived belief by ID."""
        de: DerivedBeliefEngine = app.state.derived_engine
        belief_id = decode_path_id(request, belief_id, b"/api/derived/")
        b = de.derived_beliefs.get(belief_id)
        if not b:
            raise HTTPException(status_code=404, detail=f"Derived belief '{belief_id}' not found")
        return {
            "belief_id": b.belief_id,
            "pending_revalidation": de.is_pending,
            "rule_id": b.rule_id,
            "params": b.params,
            "research_state": b.research_state,
            "storage_status": b.storage_status,
            "confidence": b.confidence,
            "conflict_flag": b.conflict_flag,
            "evidence_ids": sorted(b.evidence_ids),
            "active_supports": sorted(b.active_supports),
            "parent_belief_ids": sorted(b.parent_belief_ids),
            "explanation": b.explanation,
            "version": b.version,
        }

    @app.post("/api/derived/register", response_model=dict)
    @serialized
    def register_derived_rule(spec: dict) -> dict:
        """Register a new derived-belief rule specification."""
        reg: DerivationRegistry = app.state.registry
        try:
            rule_spec = RuleSpec(
                belief_id=spec["belief_id"],
                rule_id=spec["rule_id"],
                params=spec.get("params", {}),
                evidence_ids=frozenset(spec.get("evidence_ids", [])),
                parent_belief_ids=frozenset(spec.get("parent_belief_ids", [])),
            )
        except KeyError as exc:
            raise HTTPException(status_code=422, detail=f"Missing field: {exc}") from exc
        if rule_spec.rule_id not in DerivationRuleId:
            raise RequestValidationError([
                {"loc": ("body", "rule_id"), "msg": "Unknown rule_id", "type": "value_error"},
            ])
        reg.register(rule_spec)
        derived_count = 0
        eng: RevalidationEngine = app.state.engine
        if eng.last_system_time is not None and not eng.degraded:
            derived_count = app.state.derived_engine.bootstrap_derived()
        return {
            "registered": rule_spec.belief_id,
            "rule_id": rule_spec.rule_id,
            "derived_belief_count": derived_count,
        }

    @app.get("/api/derived-metrics", response_model=dict)
    @serialized
    def get_derived_metrics() -> dict:
        """Return the workload metrics from the most recent derived-belief evaluation."""
        de: DerivedBeliefEngine = app.state.derived_engine
        if de.is_pending or de.last_error:
            return {"message": "Derived revalidation is pending", "pending_revalidation": de.is_pending, "error": de.last_error}
        if de.last_metrics is None:
            return {"message": "No derived evaluation has been run yet."}
        return de.last_metrics.to_dict()

    @app.post("/api/derived/reconcile", response_model=dict)
    @serialized
    def trigger_derived_reconcile(req: Optional[ReconcileRequest] = None) -> dict:
        """Run the bound reconciliation and return its derived comparison."""
        return trigger_reconcile(req).derived

    def check_origin():
        check = getattr(app.state, "require_current", None)
        if check is not None:
            check()

    @serialized
    def generate_presentation() -> dict[str, str]:
        binding = ledger.get_binding()
        if not binding:
            raise HTTPException(status_code=409, detail="Bootstrap a corpus first")
        target = corpus_path(binding.corpus_root)
        try:
            LiveGraphifyPipeline(target, engine=engine).verify_ledger_compatibility()
            parent = corpus_path(target / "graphify-presentation")
            corpus_path(parent / "graphify-out")
            corpus_path(target / "graphify-out")
            for filename in (*presentation_files, "manifest.json"):
                corpus_path(parent / "graphify-out" / filename)
            identity = compute_corpus_identity(target)
            if identity["snapshot_hash"] != binding.last_snapshot_hash:
                raise ValueError("Reconcile source changes before generating presentation")
            published = corpus_path(parent / "ri-presentation.json")
            published.unlink(missing_ok=True)
            generated = run_graphify_presentation_export(target, presentation_dir=parent)
            if compute_corpus_identity(target) != identity:
                raise ValueError("Source changed during presentation generation")
            published.write_text(binding.last_snapshot_hash, encoding="ascii")
        except GraphifyExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {key: f"/api/presentation/{path.name}" for key, path in generated.items()
                if path.name in presentation_files}

    @app.post("/api/presentation")
    def publish_current_presentation() -> dict[str, str]:
        check_origin()
        result = generate_presentation()
        check_origin()
        return result

    presentation_files = {
        "graph.json": "application/json",
        "graph.html": "text/html",
        "GRAPH_REPORT.md": "text/markdown",
    }

    @app.get("/api/presentation/{artifact}", response_class=FileResponse)
    @serialized
    def get_presentation(artifact: str) -> FileResponse:
        check_origin()
        binding = ledger.get_binding()
        if not binding or artifact not in presentation_files:
            raise HTTPException(status_code=404, detail="Presentation artifact unavailable")
        parent = corpus_path(Path(binding.corpus_root) / "graphify-presentation")
        marker = corpus_path(parent / "ri-presentation.json")
        path = corpus_path(parent / "graphify-out" / artifact)
        if not marker.is_file() or marker.read_text(encoding="ascii") != binding.last_snapshot_hash or not path.is_file():
            raise HTTPException(status_code=404, detail="Presentation artifact unavailable")
        return FileResponse(path, media_type=presentation_files[artifact],
                            filename=artifact if artifact == "graph.html" else None,
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.get("/api/graphify/capabilities")
    @serialized
    def graphify_capabilities() -> graphify_product.Capabilities:
        return graphify_product.capabilities(ledger.get_binding() is not None)

    def run_graphify_operation(action, *, clustered: bool = False):
        check_origin()
        try:
            snapshot = graphify_product.GraphSnapshot.load(ledger.get_binding(), clustered=clustered)
            result = action(snapshot)
            check_origin()
            return result
        except graphify_product.GraphifyProductError as exc:
            raise HTTPException(exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
        except (ValueError, OSError, GraphifyExecutionError) as exc:
            raise HTTPException(409, detail={"code": "graph_unusable",
                                             "message": "Source Analysis paths or source changed"}) from exc

    @app.post("/api/graphify/query")
    @serialized
    def graphify_query(request: graphify_product.QueryRequest) -> graphify_product.QueryResult:
        return run_graphify_operation(lambda snapshot: graphify_product.query(snapshot, request))

    @app.post("/api/graphify/incremental-preview")
    @serialized
    def graphify_incremental_preview() -> IncrementalPreview:
        binding = ledger.get_binding()
        if binding is None:
            raise HTTPException(409, detail={"code": "unbound", "message": "Bootstrap a corpus first"})
        try:
            return preview(LiveGraphifyPipeline(binding.corpus_root, engine=engine))
        except graphify_product.GraphifyProductError as exc:
            raise HTTPException(exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
        except (ValueError, OSError, GraphifyExecutionError, CorpusBindingError) as exc:
            raise HTTPException(409, detail={"code": "incremental_unusable",
                                             "message": "Staged Source Analysis output could not be verified"}) from exc

    @app.get("/api/graphify/architecture")
    @serialized
    def graphify_architecture(community: int | None = Query(default=None, ge=0)) -> graphify_product.Architecture:
        return run_graphify_operation(lambda snapshot: graphify_product.architecture(snapshot, community), clustered=True)

    @app.post("/api/graphify/exports/{format}")
    @serialized
    def graphify_export(format: graphify_product.ExportFormat) -> graphify_product.Artifact:
        return run_graphify_operation(lambda snapshot: graphify_product.generate_export(snapshot, format), clustered=True)

    @app.get("/api/graphify/exports/{format}", response_class=FileResponse)
    @serialized
    def graphify_download(format: graphify_product.ExportFormat) -> FileResponse:
        path, artifact = run_graphify_operation(lambda snapshot: graphify_product.read_export(snapshot, format),
                                                clustered=True)
        return FileResponse(path, filename=artifact.filename, media_type="application/octet-stream",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index():
            index_path = STATIC_DIR / "index.html"
            if index_path.exists():
                return FileResponse(index_path)
            return {"message": "Resilient Intelligence API online. Static UI file pending."}

    app.state.project_operations = {
        "bootstrap": trigger_bootstrap,
        "reconcile": trigger_reconcile,
        "presentation": generate_presentation,
    }
    app.state.operation_lock = operation
    app.include_router(dependency_view.routes(engine, dag, ledger, derived_engine, operation))
    return app


_DEFAULT_APP: Optional[FastAPI] = None


def __getattr__(name: str) -> Any:
    """Lazy ASGI entrypoint (`uvicorn ri.app:app`) preventing import-time DB creation."""
    global _DEFAULT_APP
    if name == "app":
        if _DEFAULT_APP is None:
            _DEFAULT_APP = create_app()
        return _DEFAULT_APP
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

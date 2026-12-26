"""Local RI application with durable project management."""
from contextlib import asynccontextmanager
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from ri import project_answers, project_git, project_intelligence, project_knowledge, project_workflows
from ri.app import create_app
from ri.config import get_data_dir
from ri.project_store import ImportProject, Operation, Project, ProjectStore, StartOperation


_JOB_ONLY = {"/api/bootstrap", "/api/reconcile", "/api/derived/reconcile"}


class ProjectWorkspace:
    def __init__(self, store: ProjectStore):
        self.store = store

    async def __call__(self, scope, receive, send):
        project_id = scope["path_params"]["project_id"]
        path = scope["path"][len(scope["root_path"]):]
        if not path.startswith("/api/"):
            response = JSONResponse({"detail": "Project API route not found"}, status_code=404)
        elif scope["method"] == "POST" and path.rstrip("/") in _JOB_ONLY:
            response = JSONResponse({"detail": "Use the project index or refresh operation"}, status_code=409)
        else:
            try:
                if self.store.active(project_id):
                    raise HTTPException(409, "Index operation in progress. Retry when it finishes.")
                app = self.store.get_app(project_id)
            except HTTPException as exc:
                response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
            else:
                await app(scope, receive, send)
                return
        await response(scope, receive, send)


def create_product_app() -> FastAPI:
    """Create the one-worker product server alongside the accepted single-corpus API."""
    data = Path(os.environ["RI_PROJECTS_DIR"]) if "RI_PROJECTS_DIR" in os.environ else get_data_dir() / "projects"
    roots = tuple(Path(entry) for entry in os.environ.get("RI_IMPORT_ROOTS", "").split(os.pathsep) if entry)
    store = ProjectStore(data, roots)
    try:
        app = create_app()
    except BaseException:
        store.close()
        raise
    base_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(instance):
        try:
            async with base_lifespan(instance):
                yield
        finally:
            store.close()

    app.router.lifespan_context = lifespan
    app.state.projects = store
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin is not None:
            try:
                parsed = urlsplit(origin)
                allowed = parsed.scheme in {"http", "https"} and parsed.hostname in {"127.0.0.1", "localhost"}
            except ValueError:
                allowed = False
            if not allowed:
                return JSONResponse({"detail": "RI accepts requests from local clients"}, status_code=403)
        return await call_next(request)

    @app.get("/api/projects", tags=["Projects"])
    def projects() -> dict:
        return {"projects": store.list_projects(), "import_enabled": bool(store.import_roots)}

    @app.post("/api/projects", status_code=201, tags=["Projects"])
    def import_project(request: ImportProject) -> Project:
        try:
            return store.add(request)
        except (OSError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/projects/{project_id}", tags=["Projects"])
    def project(project_id: str) -> Project:
        return store.get(project_id)

    @app.get("/api/projects/{project_id}/changes", tags=["Projects"])
    def changes(project_id: str) -> dict[str, list[str]]:
        try:
            return store.changes(project_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/projects/{project_id}/operations", status_code=202, tags=["Projects"])
    def start_operation(project_id: str, request: StartOperation) -> Operation:
        try:
            return store.start(project_id, request)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/projects/{project_id}/operations/{operation_id}", tags=["Projects"])
    def get_operation(project_id: str, operation_id: str) -> Operation:
        return store.operation(project_id, operation_id)

    @app.post("/api/projects/{project_id}/operations/{operation_id}/cancel", tags=["Projects"])
    def cancel_operation(project_id: str, operation_id: str) -> Operation:
        return store.cancel(project_id, operation_id)

    from ri import guidance
    app.include_router(guidance.routes(store))
    app.include_router(project_intelligence.routes(store))
    app.include_router(project_answers.routes(store))
    app.include_router(project_knowledge.routes(store))
    app.include_router(project_git.routes(store))
    app.include_router(project_workflows.routes(store))
    app.mount("/api/projects/{project_id}/workspace", ProjectWorkspace(store))
    return app

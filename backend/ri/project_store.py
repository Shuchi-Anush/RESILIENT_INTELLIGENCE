"""Persistent local project registry and bounded indexing worker."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import ast
import time
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ri.app import BootstrapRequest, ReconcileRequest, create_app
from ri.config import local_workspace_path
from ri.graphify_product import _regular
from ri.project_source import authorized_origin, collect_source, plain_path


def _rename_stage(source: Path, destination: Path) -> None:
    # A scanner can briefly hold an exclusive handle during a directory swap.
    for delay in (0.05, 0.15, 0.35, 0.75, None):
        try:
            source.rename(destination)
            return
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in {5, 32, 33} or destination.exists():
                raise
            time.sleep(delay)


_LOG = logging.getLogger(__name__)
_ACTIVE = {"queued", "running"}
_ID = re.compile(r"[a-f0-9]{12}")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE COLLATE NOCASE,
    indexed INTEGER NOT NULL DEFAULT 0 CHECK(indexed IN (0,1))
);
CREATE TABLE IF NOT EXISTS walkthrough (
    project_id TEXT NOT NULL REFERENCES projects(id), step TEXT NOT NULL,
    sequence INTEGER NOT NULL, snapshot_hash TEXT NOT NULL, PRIMARY KEY(project_id, step)
);
CREATE TABLE IF NOT EXISTS operations (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL, state TEXT NOT NULL, stage TEXT NOT NULL,
    error TEXT, result TEXT, before_binding TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS operation_active
    ON operations(project_id) WHERE state IN ('queued','running');
CREATE INDEX IF NOT EXISTS operation_latest ON operations(project_id, created_at DESC);
"""


class ImportProject(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    name: str | None = Field(default=None, max_length=100)


class StartOperation(BaseModel):
    kind: Literal["index", "refresh"]
    valid_time: str | None = None
    valid_to: str | None = None


class Operation(BaseModel):
    id: str
    kind: Literal["index", "refresh"]
    state: Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
    stage: str
    error: str | None = None
    result: dict[str, Any] | None = None
    created_at: str
    updated_at: str


class Project(BaseModel):
    id: str
    name: str
    path: str
    indexed: bool
    operation: Operation | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _operation(row) -> Operation:
    fields = dict(row)
    fields["result"] = json.loads(fields["result"]) if fields["result"] else None
    return Operation.model_validate(fields)


class ProjectStore:
    """One process owns a local store. Each project has its own corpus and ledger."""

    def __init__(self, directory: Path, import_roots: tuple[Path, ...]):
        self.root = local_workspace_path(directory)
        self.root.mkdir(parents=True, exist_ok=True)
        self.import_roots = tuple(plain_path(root) for root in import_roots)
        self.lock = RLock()
        self._apps: dict[str, FastAPI] = {}
        self.lease = sqlite3.connect(local_workspace_path(self.root / "lease.db"), timeout=0, check_same_thread=False)
        self.db = None
        try:
            self.lease.execute("BEGIN EXCLUSIVE")
            self.db = sqlite3.connect(local_workspace_path(self.root / "projects.db"), check_same_thread=False)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.executescript(_SCHEMA)
            self._recover()
        except BaseException:
            if self.db is not None:
                self.db.close()
            self.lease.close()
            raise
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ri-index")

    def close(self):
        self.worker.shutdown(wait=True, cancel_futures=True)
        with self.lock:
            for app in self._apps.values():
                app.state.ledger.close()
            self.db.close()
            self.lease.close()

    def _directory(self, project_id: str) -> Path:
        if not _ID.fullmatch(project_id):
            raise HTTPException(404, "Project not found")
        return local_workspace_path(self.root / project_id)

    def corpus(self, project_id: str) -> Path:
        return local_workspace_path(self._directory(project_id) / "c")

    def _read_project(self, project_id: str):
        row = self.db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Project not found")
        return row

    def get(self, project_id: str) -> Project:
        with self.lock:
            project = dict(self._read_project(project_id))
            row = self.db.execute(
                "SELECT * FROM operations WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,),
            ).fetchone()
            return Project(**project, operation=_operation(row) if row else None)

    def list_projects(self) -> list[Project]:
        with self.lock:
            return [self.get(row["id"]) for row in self.db.execute("SELECT id FROM projects ORDER BY name,id")]

    def active(self, project_id: str) -> bool:
        operation = self.get(project_id).operation
        return operation is not None and operation.state in _ACTIVE

    def original(self, project_id: str) -> Path:
        return authorized_origin(Path(self.get(project_id).path), self.import_roots, self.root)

    def add(self, request: ImportProject) -> Project:
        origin = authorized_origin(Path(request.path), self.import_roots, self.root)
        with self.lock, self.db:
            if row := self.db.execute("SELECT id FROM projects WHERE path=?", (str(origin),)).fetchone():
                return self.get(row["id"])
            if self.db.execute("SELECT count(*) FROM projects").fetchone()[0] >= 64:
                raise HTTPException(409, "This local store supports up to 64 registered projects")
            project_id = uuid4().hex[:12]
            directory = self._directory(project_id)
            directory.mkdir()
            try:
                if not collect_source(origin, self.corpus(project_id)):
                    raise ValueError("No supported source files found")
                self.db.execute("INSERT INTO projects(id,name,path) VALUES(?,?,?)",
                                (project_id, (request.name or "").strip() or origin.name, str(origin)))
                return self.get(project_id)
            except BaseException:
                self._remove(directory, self.root)
                raise

    def require_current(self, project_id: str) -> None:
        """Check the original checkout, not just the last managed copy."""
        try:
            changed = any(self.changes(project_id).values())
        except (OSError, ValueError) as exc:
            raise HTTPException(409, {"code": "source_changed",
                                      "message": "Source unavailable. Check access and refresh Changes."}) from exc
        if changed or self.active(project_id):
            raise HTTPException(409, {"code": "source_changed",
                                      "message": "Source changed. Refresh Changes before using the Code Graph."})

    def changes(self, project_id: str) -> dict[str, list[str]]:
        return self.change_inventory(project_id)[0]

    def change_inventory(self, project_id: str):
        if self.active(project_id):
            raise HTTPException(409, "Index operation is in progress")
        original = collect_source(self.original(project_id))
        current = collect_source(self.corpus(project_id))
        delta = {"added": sorted(original.keys() - current.keys()),
                "removed": sorted(current.keys() - original.keys()),
                "modified": sorted(name for name in original.keys() & current.keys() if original[name] != current[name])}
        return delta, original

    def get_app(self, project_id: str) -> FastAPI:
        with self.lock:
            self._read_project(project_id)
            if project_id not in self._apps:
                path = self._directory(project_id)
                self._apps[project_id] = create_app(db_path=path / "ledger.db", codebase_path=self.corpus(project_id))
            self._apps[project_id].state.require_current = lambda: self.require_current(project_id)
            return self._apps[project_id]

    def operation(self, project_id: str, operation_id: str) -> Operation:
        with self.lock:
            row = self.db.execute("SELECT * FROM operations WHERE project_id=? AND id=?",
                                  (project_id, operation_id)).fetchone()
            if row is None:
                raise HTTPException(404, "Operation not found")
            return _operation(row)

    def start(self, project_id: str, request: StartOperation) -> Operation:
        from ri.belief_dag import validity_interval

        validity_interval(request.valid_time, request.valid_to)
        with self.lock:
            project = self.get(project_id)
            if self.active(project_id):
                raise HTTPException(409, "An index operation is already active for this project")
            if request.kind == "refresh" and not project.indexed:
                raise HTTPException(409, "Index this project before refreshing it")
            if self.db.execute("SELECT count(*) FROM operations WHERE state IN ('queued','running')").fetchone()[0] >= 8:
                raise HTTPException(409, "The local indexing queue is full")
            operation_id = uuid4().hex[:12]
            now = _now()
            with self.db:
                self.db.execute("INSERT INTO operations(id,project_id,kind,state,stage,created_at,updated_at) "
                                "VALUES(?,?,?,'queued','queued',?,?)",
                                (operation_id, project_id, request.kind, now, now))
            queued = self.operation(project_id, operation_id)
            self.worker.submit(self._run, project_id, operation_id, request)
            return queued

    def cancel(self, project_id: str, operation_id: str) -> Operation:
        with self.lock:
            current = self.operation(project_id, operation_id)
            if current.state == "running":
                raise HTTPException(409, "This operation is already running. It will finish or time out safely.")
            if current.state == "queued":
                self._update(operation_id, "cancelled", "cancelled")
            return self.operation(project_id, operation_id)

    def _update(self, operation_id, state, stage, *, error=None, result=None):
        with self.lock, self.db:
            self.db.execute("UPDATE operations SET state=?,stage=?,error=?,result=?,updated_at=? WHERE id=?",
                            (state, stage, error, json.dumps(result) if result is not None else None, _now(), operation_id))

    def _checkpoint(self, project_id: str) -> list | None:
        path = local_workspace_path(self._directory(project_id) / "ledger.db")
        if not path.exists():
            return None
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as ledger:
            row = ledger.execute("SELECT snapshot_sequence,last_snapshot_hash FROM ledger_binding").fetchone()
            return list(row) if row else None

    def _remove(self, path: Path, parent: Path):
        safe = local_workspace_path(path)
        if safe.parent != parent or not safe.is_relative_to(self.root):
            raise RuntimeError("Refusing to remove an unowned project staging directory")
        if safe.exists():
            # The renamed rollback tree can exceed MAX_PATH at nested cache
            # files even when the original corpus was short enough to index.
            target = "\\\\?\\" + str(safe) if os.name == "nt" else safe
            shutil.rmtree(target)

    def _recover_swap(self, project_id: str, before):
        directory = self._directory(project_id)
        previous = local_workspace_path(directory / "previous")
        corpus = self.corpus(project_id)
        current = self._checkpoint(project_id)
        if previous.exists():
            if current == before:
                self._remove(corpus, directory)
                _rename_stage(previous, corpus)
            else:
                self._remove(previous, directory)
        self._remove(directory / "incoming", directory)
        return current is not None

    def work_memory(self, project_id: str) -> Path:
        """Keep native memory outside the corpus swap, under the operation lock."""
        corpus = self.corpus(project_id)
        durable = local_workspace_path(corpus.parent / "work-memory")
        legacy = local_workspace_path(corpus / "graphify-presentation/graphify-out/memory")
        for note in legacy.glob("*.md"):
            content = _regular(note, 1024 * 1024).read_bytes()
            archive = local_workspace_path(durable / "legacy" / note.name)
            if archive.exists():
                if _regular(archive, 1024 * 1024).read_bytes() != content:
                    raise ValueError("Conflicting legacy work-memory records require review")
                continue
            archive.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=archive.parent, suffix=".part", delete=False) as staged:
                staged.write(content)
            Path(staged.name).replace(archive)
        return durable

    def _recover(self):
        rows = self.db.execute("SELECT * FROM operations WHERE state IN ('queued','running')").fetchall()
        for row in rows:
            before = json.loads(row["before_binding"]) if row["before_binding"] else None
            indexed = self._recover_swap(row["project_id"], before)
            with self.db:
                self.db.execute("UPDATE projects SET indexed=? WHERE id=?", (indexed, row["project_id"]))
                self.db.execute("UPDATE operations SET state='interrupted',stage='interrupted',error=?,updated_at=? WHERE id=?",
                                ("Stopped before completion. Inspect the committed snapshot and retry.", _now(), row["id"]))

    def _run(self, project_id: str, operation_id: str, request: StartOperation):
        with self.lock:
            if self.operation(project_id, operation_id).state != "queued":
                return
            self._update(operation_id, "running", "copying")
        before = None
        result = {}
        app_lock = None
        try:
            directory = self._directory(project_id)
            incoming = local_workspace_path(directory / "incoming")
            corpus = self.corpus(project_id)
            inventory = collect_source(self.original(project_id), incoming)
            for relative in inventory:
                if relative.endswith(".py"):
                    try:
                        ast.parse((incoming / relative).read_bytes(), filename=relative)
                    except SyntaxError as exc:
                        raise ValueError(f"Python syntax error in {relative} at line {exc.lineno}. "
                                         "Fix the source and refresh again.") from exc
            if not inventory and not self.get(project_id).indexed:
                raise ValueError("No supported source files found")
            app = self.get_app(project_id)
            app.state.operation_lock.acquire()
            app_lock = app.state.operation_lock
            before = self._checkpoint(project_id)
            self.work_memory(project_id)
            with self.lock, self.db:
                self.db.execute("UPDATE operations SET before_binding=? WHERE id=?",
                                (json.dumps(before), operation_id))
            _rename_stage(corpus, local_workspace_path(directory / "previous"))
            _rename_stage(incoming, corpus)
            callbacks = app.state.project_operations
            times = {"valid_time": request.valid_time, "valid_to": request.valid_to}
            if before is None:
                self._update(operation_id, "running", "indexing")
                result["bootstrap"] = callbacks["bootstrap"](BootstrapRequest(**times))
            else:
                self._update(operation_id, "running", "revalidating")
                result["reconciliation"] = callbacks["reconcile"](
                    ReconcileRequest(codebase_path=str(corpus), **times),
                ).model_dump()
            self._update(operation_id, "running", "presentation", result=result)
            result["presentation"] = callbacks["presentation"]()
            if before is not None:
                from ri.research_receipts import capture
                result["comparator_receipt"] = capture(
                    app.state, operation_id, before, result["reconciliation"],
                )
                app.state.last_research_operation = operation_id
            self._remove(directory / "previous", directory)
            indexed = self._checkpoint(project_id) is not None
            with self.lock, self.db:
                self.db.execute("UPDATE projects SET indexed=? WHERE id=?", (indexed, project_id))
            # Release the per-project operation lock before publishing terminal state so
            # subsequent valid requests observing "succeeded" cannot hit a stale project_busy.
            if app_lock is not None:
                app_lock.release()
                app_lock = None
            self._update(operation_id, "succeeded", "complete", result=result)
        except Exception as error:
            _LOG.exception("Project operation failed for %s", project_id)
            message = str(error.detail if isinstance(error, HTTPException) else error)
            try:
                indexed = self._recover_swap(project_id, before)
                with self.lock, self.db:
                    self.db.execute("UPDATE projects SET indexed=? WHERE id=?", (indexed, project_id))
            except Exception:
                _LOG.exception("Project snapshot recovery failed for %s", project_id)
                message += " | Snapshot recovery failed. Restart and inspect the project before retrying."
            if app_lock is not None:
                app_lock.release()
                app_lock = None
            self._update(operation_id, "failed", "error", error=message[:1000], result=result or None)
        finally:
            if app_lock is not None:
                app_lock.release()

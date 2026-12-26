"""Read-only source browsing and native tool handoff for registered projects."""
from __future__ import annotations

import asyncio
import hashlib
from importlib.util import find_spec
import os
from pathlib import Path
import stat
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from graphify.detect import FileType, _is_sensitive, classify_file
from pydantic import BaseModel, Field

from ri.config import local_workspace_path
from ri.graphify_product import GraphifyProductError, GraphSnapshot, SnapshotIdentity
from ri.live_pipeline import EXPECTED_GRAPHIFY_VERSION, GraphifyExecutionError, resolve_graphify_runtime
from ri.project_source import _EXCLUDED_DIRS, _MAX_ENTRIES, _METADATA, _PRIVATE_NAMES, linked, plain_path

_MAX_SOURCE_BYTES = 1024 * 1024
_MCP_PROBE_SLOT = BoundedSemaphore(1)
_MCP_PROBE_SECONDS = 15


class SourceFile(BaseModel):
    path: str
    bytes: int
    kind: Literal["code", "document"]


class SourceInventory(BaseModel):
    files: list[SourceFile]
    total: int
    offset: int
    limit: int
    view: Literal["working_tree"] = "working_tree"


class SourceLine(BaseModel):
    number: int
    text: str


class SourcePreview(BaseModel):
    path: str
    lines: list[SourceLine]
    total_lines: int
    sha256: str
    view: Literal["working_tree"] = "working_tree"


class McpIntegration(BaseModel):
    available: bool
    reason: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    snapshot: SnapshotIdentity | None = None


class ProjectIntegrations(BaseModel):
    graphify_version: str = EXPECTED_GRAPHIFY_VERSION
    mcp: McpIntegration
    ri_agent: McpIntegration | None = None


class McpHealth(BaseModel):
    state: Literal["ready", "unavailable", "busy", "stale", "timeout", "error"]
    reason: str | None = None
    snapshot: SnapshotIdentity | None = None
    server: str | None = None
    tools: list[str] = Field(default_factory=list)
    graph_stats: str | None = None


def _native_mcp_config(snapshot: GraphSnapshot) -> McpIntegration:
    runtime = resolve_graphify_runtime()
    graph = snapshot.root / "graphify-out/graph.json"
    return McpIntegration(
        available=True, command=runtime["python_executable"], cwd=str(snapshot.root),
        args=["-I", "-B", "-m", "graphify.serve", "--graph", str(graph), "--transport", "stdio"],
        env={"GRAPHIFY_BACKEND": "none", "GRAPHIFY_QUERY_LOG_DISABLE": "1", "GRAPHIFY_OUT": "graphify-out",
             "GRAPHIFY_ALLOW_LOCAL_PROVIDERS": "0", "GRAPHIFY_NO_AUTO_REFRESH": "1", "GIT_OPTIONAL_LOCKS": "0",
             "GIT_CEILING_DIRECTORIES": str(snapshot.root.parent)},
        snapshot=snapshot.identity,
    )


async def _mcp_stats(configuration: McpIntegration, node_count: int) -> McpHealth:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=configuration.command, args=configuration.args,
                                 cwd=configuration.cwd, env={**configuration.env, "PATH": ""})
    with open(os.devnull, "w") as errlog:
        async with asyncio.timeout(_MCP_PROBE_SECONDS), stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as client:
                initialized = await client.initialize()
                listing = await client.list_tools()
                names = sorted(tool.name for tool in listing.tools)
                if initialized.server_info.name != "graphify" or "graph_stats" not in names or len(names) > 100:
                    raise ValueError("Unexpected MCP server identity or tool list")
                report = await client.call_tool("graph_stats", {})
                text = "\n".join(item.text for item in report.content if item.type == "text")
                if report.is_error or len(text) > 4096 or f"Nodes: {node_count}" not in text.splitlines():
                    raise ValueError("MCP returned graph statistics for a different graph")
    return McpHealth(state="ready", snapshot=configuration.snapshot, server=initialized.server_info.name,
                     tools=names, graph_stats=text)


def _source_kind(path: Path) -> Literal["code", "document"] | None:
    name = path.name.casefold()
    if name in _PRIVATE_NAMES or name.startswith(".env") or _is_sensitive(path):
        return None
    kind = classify_file(path)
    if kind == FileType.CODE:
        return "code"
    if kind == FileType.DOCUMENT or name in _METADATA:
        return "document"
    return None


def _regular_source(root: Path, name: str) -> tuple[Path, os.stat_result]:
    try:
        parts = name.split("/")
        if (not all(part and part not in {".", ".."} and part.casefold() not in _EXCLUDED_DIRS for part in parts)
                or any(char in name for char in '\\:<>"|?*\x00')):
            raise ValueError("Expected a source-relative path")
        path = plain_path(root / name)
        if not path.is_relative_to(root) or path.relative_to(root).as_posix() != name:
            raise ValueError("Source escaped the project boundary")
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _source_kind(path) is None):
            raise ValueError("Source is not a singly linked regular file")
    except (ValueError, OSError) as exc:
        raise HTTPException(404, detail="Source file unavailable") from exc
    return path, info


def _source_inventory(root: Path, prefix: str, limit: int, offset: int) -> SourceInventory:
    rows = []
    pending = [root]
    scanned = 0
    try:
        while pending:
            directory = plain_path(pending.pop())
            with os.scandir(directory) as listing:
                for entry in listing:
                    scanned += 1
                    if scanned > _MAX_ENTRIES:
                        raise HTTPException(413, detail="Managed source inventory exceeds the directory entry limit")
                    path = Path(entry.path)
                    info = path.lstat()
                    if linked(info) or entry.name.casefold() in _EXCLUDED_DIRS:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                    elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                        name = path.relative_to(root).as_posix()
                        if name.casefold().startswith(prefix.casefold()) and (kind := _source_kind(path)):
                            rows.append(SourceFile(path=name, bytes=info.st_size, kind=kind))
    except (OSError, ValueError) as exc:
        raise HTTPException(409, detail="Cannot inventory the managed source tree") from exc
    rows.sort(key=lambda entry: entry.path.casefold())
    return SourceInventory(files=rows[offset:offset + limit], total=len(rows), limit=limit, offset=offset)


def _file_stamp(info: os.stat_result) -> tuple[int, ...]:
    # Windows os.stat and os.fstat report different legacy ctime semantics.
    stable_time = getattr(info, "st_birthtime_ns", info.st_ctime_ns)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, stable_time, info.st_nlink


def _source_bytes(root: Path, name: str, max_bytes: int = _MAX_SOURCE_BYTES) -> bytes:
    path, info = _regular_source(root, name)
    if info.st_size > max_bytes:
        raise HTTPException(413, detail=f"Source file exceeds the {max_bytes // 1024} KiB preview limit")
    try:
        with path.open("rb") as stream:
            stamp = _file_stamp(info)
            if _file_stamp(os.fstat(stream.fileno())) != stamp:
                raise HTTPException(409, detail="Source changed while opening the preview")
            raw = stream.read(max_bytes + 1)
            if len(raw) != info.st_size or _file_stamp(os.fstat(stream.fileno())) != stamp:
                raise HTTPException(409, detail="Source changed while reading the preview")
        if _file_stamp(_regular_source(root, name)[1]) != stamp:
            raise HTTPException(409, detail="Source changed while reading the preview")
    except OSError as exc:
        raise HTTPException(409, detail="Source could not be read") from exc
    return raw


def _read_source(root: Path, name: str, line: int, before: int, after: int) -> SourcePreview:
    raw = _source_bytes(root, name)

    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        source = raw.decode(encoding)
        if "\x00" in source:
            raise HTTPException(415, detail="Source is not supported plain text")
    except UnicodeDecodeError as exc:
        raise HTTPException(415, detail="Source preview supports UTF-8 and BOM-marked UTF-16") from exc
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    if line > max(1, len(lines)):
        raise HTTPException(416, detail="Requested line is outside the current source file")
    first, last = max(1, line - before), min(len(lines), line + after)
    return SourcePreview(path=name, total_lines=len(lines), sha256=hashlib.sha256(raw).hexdigest(),
                         lines=[SourceLine(number=n, text=lines[n - 1]) for n in range(first, last + 1)])


def routes(store) -> APIRouter:
    """Attach project-scoped readers without exposing an arbitrary filesystem root."""
    router = APIRouter(prefix="/api/projects", tags=["Project intelligence"])

    def source_root(project_id: str) -> Path:
        store.get(project_id)
        if store.active(project_id):
            raise HTTPException(409, detail="Source is being refreshed. Retry when the operation finishes")
        try:
            root = plain_path(local_workspace_path(store.corpus(project_id)))
        except (OSError, ValueError) as exc:
            raise HTTPException(409, detail="Managed source is unavailable") from exc
        if not root.is_dir():
            raise HTTPException(409, detail="Managed source is unavailable")
        return root

    @router.get("/{project_id}/sources")
    def sources(project_id: str, prefix: Annotated[str, Query(max_length=260)] = "",
                limit: Annotated[int, Query(ge=1, le=200)] = 100,
                offset: Annotated[int, Query(ge=0)] = 0) -> SourceInventory:
        result = _source_inventory(source_root(project_id), prefix, limit, offset)
        if store.active(project_id):
            raise HTTPException(409, detail="Source refreshed during inventory. Retry the request")
        return result

    @router.get("/{project_id}/source")
    def source(project_id: str, path: Annotated[str, Query(min_length=1, max_length=500)],
               line: Annotated[int, Query(ge=1)] = 1,
               before: Annotated[int, Query(ge=0, le=100)] = 15,
               after: Annotated[int, Query(ge=0, le=180)] = 100) -> SourcePreview:
        result = _read_source(source_root(project_id), path, line, before, after)
        if store.active(project_id):
            raise HTTPException(409, detail="Source refreshed during preview. Retry the request")
        return result

    @router.get("/{project_id}/integrations")
    def integrations(project_id: str) -> ProjectIntegrations:
        project = store.get(project_id)
        if find_spec("mcp") is None:
            return ProjectIntegrations(mcp=McpIntegration(
                available=False, reason="Use the Extended profile for structural MCP"))
        if not project.indexed or store.active(project_id):
            return ProjectIntegrations(mcp=McpIntegration(
                available=False, reason="Finish indexing a current project snapshot before configuring MCP"))
        try:
            store.require_current(project_id)
        except HTTPException:
            return ProjectIntegrations(mcp=McpIntegration(available=False, reason="Check the source and refresh Changes."))
        ledger = store.get_app(project_id).state.ledger
        try:
            snapshot = GraphSnapshot.load(ledger.get_binding())
            configuration = _native_mcp_config(snapshot)
        except (GraphifyExecutionError, GraphifyProductError) as exc:
            return ProjectIntegrations(mcp=McpIntegration(available=False, reason=str(exc)))
        if snapshot.root != local_workspace_path(store.corpus(project_id)) or store.active(project_id):
            return ProjectIntegrations(mcp=McpIntegration(
                available=False, reason="Project changed during graph verification. Retry when it is current"))
        # Retain the native transport for compatibility. Offer RI clients the
        # snapshot-bound service adapter instead of direct graph file access.
        agent = McpIntegration(available=True, command=configuration.command,
                               args=["-IB", str(Path(__file__).resolve().parents[1] / "cli.py"), "mcp", project_id],
                               cwd=str(Path(__file__).resolve().parents[1]), snapshot=snapshot.identity)
        return ProjectIntegrations(mcp=configuration, ri_agent=agent)

    @router.post("/{project_id}/mcp/health")
    def mcp_health(project_id: str) -> McpHealth:
        project = store.get(project_id)
        if find_spec("mcp") is None:
            return McpHealth(state="unavailable", reason="Use the Extended profile for structural MCP")
        if store.active(project_id) or not _MCP_PROBE_SLOT.acquire(blocking=False):
            return McpHealth(state="busy", reason="Wait for the current project or MCP operation")
        try:
            if not project.indexed:
                return McpHealth(state="stale", reason="Index the project before probing MCP")
            state = store.get_app(project_id).state
            if not state.operation_lock.acquire(blocking=False):
                return McpHealth(state="busy", reason="Wait for the current project operation")
            try:
                store.require_current(project_id)
                snapshot = GraphSnapshot.load(state.ledger.get_binding())
                if snapshot.root != store.corpus(project_id) or store.active(project_id):
                    return McpHealth(state="stale", reason="Project changed during graph verification")
                try:
                    result = asyncio.run(_mcp_stats(_native_mcp_config(snapshot), snapshot.node_count))
                except TimeoutError:
                    return McpHealth(state="timeout", reason="Structural MCP did not respond before the deadline")
                except (ExceptionGroup, OSError, ValueError, ImportError, RuntimeError):
                    return McpHealth(state="error", reason="Structural MCP could not verify this graph over STDIO")
                snapshot.confirm_source()
                store.require_current(project_id)
                if store.active(project_id):
                    return McpHealth(state="stale", reason="Project started refreshing during the MCP probe")
                return result
            except (HTTPException, GraphifyExecutionError, GraphifyProductError, OSError, ValueError):
                return McpHealth(state="stale", reason="Reconcile the project before probing MCP")
            finally:
                state.operation_lock.release()
        finally:
            _MCP_PROBE_SLOT.release()

    return router

"""Bounded browsing of native, snapshot-bound Graphify documentation."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import time
from typing import Annotated, Any, Literal
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from ri import native_preview
from ri.config import local_workspace_path
from ri.graphify_product import (
    Artifact, ExportFormat, GraphifyProductError, GraphSnapshot, NativeCallflowResponse,
    NativeTreeResponse, SnapshotIdentity, _regular, build_native_callflow, build_native_tree,
    generate_export, read_export,
)
from ri.live_pipeline import GraphifyExecutionError
from ri.project_source import linked

_MAX_MARKDOWN_BYTES = 1024 * 1024
_MAX_WIKI_BYTES = 64 * 1024 * 1024
_MAX_WIKI_PAGES = 6000
_MAX_LINE_CHARS = 512


def _memory_partition(path: Path) -> Path:
    path = local_workspace_path(path)
    native = Path("\\\\?\\" + str(path)) if os.name == "nt" else path
    for note in native.glob("*.md"):
        info = note.lstat()
        if linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_MARKDOWN_BYTES:
            raise ValueError("Work memory requires bounded regular local notes")
    return native


class WikiEntry(BaseModel):
    path: str
    title: str
    bytes: int
    excerpt: str


class WikiSearch(BaseModel):
    snapshot: SnapshotIdentity
    artifact_sha256: str
    total: int
    offset: int
    limit: int
    pages: list[WikiEntry]


class MarkdownPage(BaseModel):
    snapshot: SnapshotIdentity
    artifact_sha256: str
    content_sha256: str
    path: str
    title: str
    markdown: str
    start_line: int
    end_line: int
    total_lines: int
    next_line: int | None
    truncated_lines: bool


class WorkMemorySaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=400)
    answer: str = Field(min_length=1, max_length=2000)
    source_nodes: list[str] = Field(default_factory=list, max_length=20)
    outcome: Literal["useful", "dead_end", "corrected"] = "useful"
    correction: str | None = Field(default=None, max_length=600)
    source_snapshot_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    corpus_id: str | None = Field(default=None, max_length=128)


class WorkMemoryRecord(BaseModel):
    path: str
    type: str = "query"
    date: str = ""
    question: str = ""
    outcome: str = ""
    correction: str = ""
    source_nodes: list[str] = Field(default_factory=list)
    source_snapshot_hash: str | None = None
    historical: bool = False


class WorkMemoryState(BaseModel):
    snapshot: SnapshotIdentity
    memory_count: int
    records: list[WorkMemoryRecord]
    preferred: list[dict[str, Any]]
    tentative: list[dict[str, Any]]
    contested: list[dict[str, Any]]
    dead_ends: list[dict[str, Any]]
    corrections: list[dict[str, Any]]
    learning_overlay: dict[str, Any]
    lessons_markdown: str
    non_authoritative_note: str = (
        "Saved Work Memory is non-authoritative. Only notes attributed to the current "
        "source snapshot contribute to its learning overlay. Historical notes remain available."
    )


def _safe_markdown_name(name: str) -> bool:
    path = PurePosixPath(name)
    return (path.suffix == ".md" and path.as_posix() == name and not path.is_absolute()
            and ".." not in path.parts and name not in {".", ".."}
            and not any(ord(char) < 32 or char in "\\:" for char in name))


def _archive_pages(archive: ZipFile):
    pages = {}
    total_bytes = 0
    for info in archive.infolist():
        if (not _safe_markdown_name(info.filename) or info.filename in pages
                or stat.S_ISLNK(info.external_attr >> 16)):
            raise GraphifyProductError(409, "unsafe_wiki", "The native wiki contains an invalid page entry")
        total_bytes += info.file_size
        if (len(pages) >= _MAX_WIKI_PAGES or total_bytes > _MAX_WIKI_BYTES
                or info.file_size > _MAX_MARKDOWN_BYTES):
            raise GraphifyProductError(413, "wiki_limit", "The native wiki exceeds the browsing size limit")
        pages[info.filename] = info
    return pages


def _read_markdown(archive, info) -> bytes:
    with archive.open(info) as stream:
        content = stream.read(_MAX_MARKDOWN_BYTES + 1)
    if len(content) > _MAX_MARKDOWN_BYTES:
        raise GraphifyProductError(413, "wiki_limit", "The native wiki page exceeds the browsing size limit")
    return content


def _title(lines: list[str], path: str) -> str:
    return next((line[2:].strip()[:300] for line in lines if line.startswith("# ") and line[2:].strip()),
                PurePosixPath(path).stem[:300])


def _page(snapshot, path, content, artifact_sha256, line, limit):
    lines = content.decode("utf8").splitlines()
    if line > max(1, len(lines)):
        raise HTTPException(416, detail={"code": "line_out_of_range", "message": "No such document line"})
    end = min(line + limit - 1, len(lines))
    selected = lines[line - 1:end]
    return MarkdownPage(
        snapshot=snapshot.identity, path=path, artifact_sha256=artifact_sha256,
        content_sha256=hashlib.sha256(content).hexdigest(), title=_title(lines, path),
        markdown="\n".join(item[:_MAX_LINE_CHARS] for item in selected),
        start_line=line, end_line=end, total_lines=len(lines),
        next_line=end + 1 if end < len(lines) else None,
        truncated_lines=any(len(item) > _MAX_LINE_CHARS for item in selected),
    )


@contextmanager
def _current_presentation(store, project_id, *, clustered=True, require_current=False):
    project = store.get(project_id)
    if not project.indexed or store.active(project_id):
        raise HTTPException(409, detail={"code": "project_unavailable", "message": "Finish indexing first"})
    state = store.get_app(project_id).state
    # Wait briefly for short sibling read checks (e.g., change-impact or concurrent mounts) without blocking on active index/refresh.
    deadline = time.monotonic() + 2.0
    while not state.operation_lock.acquire(timeout=0.05):
        if store.active(project_id):
            raise HTTPException(409, detail={"code": "project_unavailable", "message": "Finish indexing first"})
        if time.monotonic() >= deadline:
            raise HTTPException(409, detail={"code": "project_busy", "message": "Another project operation is active"})
    try:
        if not store.get(project_id).indexed or store.active(project_id):
            raise HTTPException(409, detail={"code": "project_unavailable", "message": "Finish indexing first"})
        snapshot = GraphSnapshot.load(state.ledger.get_binding(), clustered=clustered)
        if snapshot.root != store.corpus(project_id):
            raise GraphifyProductError(409, "project_changed", "Graph is not bound to the selected project")
        if require_current:
            store.require_current(project_id)
        yield snapshot
        if require_current:
            store.require_current(project_id)
        if store.active(project_id):
            raise GraphifyProductError(409, "project_changed", "Project started refreshing during this request")
        snapshot.confirm_source()
    except GraphifyProductError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
    except (BadZipFile, OSError, ValueError, GraphifyExecutionError) as exc:
        raise HTTPException(409, detail={"code": "document_unusable", "message": "Native documentation is unavailable"}) from exc
    finally:
        state.operation_lock.release()


def routes(store) -> APIRouter:
    router = APIRouter(prefix="/api/projects", tags=["Native documentation"])

    @router.post("/{project_id}/wiki")
    def prepare_wiki(project_id: str) -> Artifact:
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            try:
                _, receipt = read_export(snapshot, ExportFormat.WIKI)
                return receipt
            except GraphifyProductError as exc:
                if exc.code != "export_unavailable":
                    raise
                return generate_export(snapshot, ExportFormat.WIKI)

    @router.get("/{project_id}/wiki")
    def search_wiki(project_id: str, q: Annotated[str, Query(max_length=200)] = "",
                    offset: Annotated[int, Query(ge=0)] = 0,
                    limit: Annotated[int, Query(ge=1, le=50)] = 20) -> WikiSearch:
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            path, receipt = read_export(snapshot, ExportFormat.WIKI)
            pages = []
            total = 0
            needle = q.strip().casefold()
            with ZipFile(path) as archive:
                entries = _archive_pages(archive)
                for name in sorted(entries, key=lambda value: (value != "index.md", value.casefold(), value)):
                    in_page = offset <= total < offset + limit
                    if not needle and not in_page:
                        total += 1
                        continue
                    info = entries[name]
                    lines = _read_markdown(archive, info).decode("utf8").splitlines()
                    match = next((line for line in lines if needle in line.casefold()), None) if needle else None
                    if needle and match is None and needle not in name.casefold():
                        continue
                    if in_page:
                        excerpt = match if match is not None else next((line for line in lines if line.strip()), "")
                        # Search previews are plain text. Keep downloaded Markdown intact.
                        excerpt = re.sub(r"\*\*([^*]+)\*\*|\*([^*]+)\*", lambda m: m[1] or m[2], excerpt)
                        excerpt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", excerpt).replace("`", "")
                        pages.append(WikiEntry(path=name, title=_title(lines, name), bytes=info.file_size,
                                               excerpt=excerpt.strip()[:300]))
                    total += 1
            return WikiSearch(snapshot=snapshot.identity, artifact_sha256=receipt.sha256, total=total,
                              offset=offset, limit=limit, pages=pages)

    @router.get("/{project_id}/wiki/page")
    def wiki_page(project_id: str, path: Annotated[str, Query(min_length=1, max_length=500)],
                  line: Annotated[int, Query(ge=1)] = 1,
                  limit: Annotated[int, Query(ge=1, le=150)] = 100) -> MarkdownPage:
        if not _safe_markdown_name(path):
            raise HTTPException(422, detail={"code": "unsafe_wiki_path", "message": "Choose a native Wiki page"})
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            bundle, receipt = read_export(snapshot, ExportFormat.WIKI)
            with ZipFile(bundle) as archive:
                entry = _archive_pages(archive).get(path)
                if entry is None:
                    raise HTTPException(404, detail={"code": "wiki_page_missing", "message": "Wiki page not found"})
                content = _read_markdown(archive, entry)
            return _page(snapshot, path, content, receipt.sha256, line, limit)

    @router.get("/{project_id}/architecture-document")
    def architecture_document(project_id: str, line: Annotated[int, Query(ge=1)] = 1,
                              limit: Annotated[int, Query(ge=1, le=150)] = 100) -> MarkdownPage:
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            report = _regular(snapshot.root / "graphify-presentation/graphify-out/GRAPH_REPORT.md", _MAX_MARKDOWN_BYTES)
            content = report.read_bytes()
            return _page(snapshot, report.name, content, hashlib.sha256(content).hexdigest(), line, limit)

    @router.get("/{project_id}/tree")
    def native_tree(project_id: str) -> NativeTreeResponse:
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            return build_native_tree(snapshot)

    @router.get("/{project_id}/callflow")
    def native_callflow(project_id: str, max_sections: Annotated[int, Query(ge=1, le=20)] = 12) -> NativeCallflowResponse:
        with _current_presentation(store, project_id, require_current=True) as snapshot:
            return build_native_callflow(snapshot, max_sections=max_sections)

    @router.get("/{project_id}/native-preview/capabilities")
    def native_preview_capabilities(project_id: str) -> dict[str, bool]:
        store.get(project_id)
        return native_preview.capability_state()

    @router.get("/{project_id}/native-preview")
    def native_source_preview(project_id: str, path: Annotated[str, Query(min_length=1, max_length=500)]) -> native_preview.NativeFilePreview:
        return native_preview.inspect(store, project_id, path)

    def _build_work_memory_state(snapshot: GraphSnapshot, memory_root) -> WorkMemoryState:
        from graphify.reflect import LEARNING_SIDECAR_NAME, aggregate_lessons, load_learning_overlay, load_memory_docs, reflect

        gout = snapshot.root / "graphify-presentation/graphify-out"
        graph_path = gout / "graph.json"
        snapshot_hash = snapshot.identity.snapshot_hash
        mem_dir = _memory_partition(memory_root / snapshot_hash)
        docs = []
        if memory_root.exists():
            for partition in memory_root.iterdir():
                if partition.name != "legacy" and not re.fullmatch(r"[a-f0-9]{64}", partition.name):
                    continue
                directory = mem_dir if partition.name == snapshot_hash else _memory_partition(partition)
                docs.extend((partition.name, doc) for doc in load_memory_docs(directory))
        if any(partition == snapshot_hash for partition, _ in docs):
            lessons_path = local_workspace_path(gout / "reflections" / "LESSONS.md")
            for output in (lessons_path, local_workspace_path(gout / LEARNING_SIDECAR_NAME)):
                if output.exists():
                    _regular(output, _MAX_MARKDOWN_BYTES)
            _, agg = reflect(mem_dir, lessons_path, graph_path=graph_path)
            lessons_md = lessons_path.read_text(encoding="utf8") if lessons_path.is_file() else ""
            overlay = load_learning_overlay(graph_path)
        else:
            agg = aggregate_lessons([])
            lessons_md = ""
            overlay = {}
        records = [
            WorkMemoryRecord(
                path=f"{partition}/{d['_path']}",
                type=str(d.get("type") or "query"),
                date=str(d.get("date") or ""),
                question=str(d.get("question") or ""),
                outcome=str(d.get("outcome") or ""),
                correction=str(d.get("correction") or ""),
                source_nodes=[str(x) for x in (d.get("source_nodes") or [])],
                source_snapshot_hash=None if partition == "legacy" else partition,
                historical=partition != snapshot_hash,
            )
            for partition, d in sorted(docs, key=lambda item: (item[1].get("date", ""), item[1]["_path"]), reverse=True)
        ]
        return WorkMemoryState(
            snapshot=snapshot.identity,
            memory_count=len(records),
            records=records[:50],
            preferred=list(agg.get("preferred") or []),
            tentative=list(agg.get("tentative") or []),
            contested=list(agg.get("contested") or []),
            dead_ends=list(agg.get("dead_ends") or []),
            corrections=list(agg.get("corrections") or []),
            learning_overlay=overlay,
            lessons_markdown=lessons_md,
        )

    @router.get("/{project_id}/work-memory")
    def get_work_memory(project_id: str) -> WorkMemoryState:
        with _current_presentation(store, project_id) as snapshot:
            return _build_work_memory_state(snapshot, store.work_memory(project_id))

    @router.post("/{project_id}/work-memory")
    def save_work_memory(project_id: str, request: WorkMemorySaveRequest) -> WorkMemoryState:
        from graphify.ingest import save_query_result

        if request.outcome == "corrected" and not request.correction:
            raise HTTPException(422, detail="Provide correction text when outcome is 'corrected'")
        with _current_presentation(store, project_id) as snapshot:
            if ((request.source_snapshot_hash is not None and request.source_snapshot_hash != snapshot.identity.snapshot_hash)
                    or (request.corpus_id is not None and request.corpus_id != snapshot.identity.corpus_id)):
                raise HTTPException(409, detail={"code": "memory_snapshot_changed", "message": "Refresh the answer before saving"})
            memory_root = store.work_memory(project_id)
            mem_dir = _memory_partition(memory_root / snapshot.identity.snapshot_hash)
            save_query_result(
                question=request.question,
                answer=request.answer,
                memory_dir=mem_dir,
                source_nodes=request.source_nodes,
                outcome=request.outcome,
                correction=request.correction,
            )
            return _build_work_memory_state(snapshot, memory_root)

    return router

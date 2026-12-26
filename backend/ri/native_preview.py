"""Isolated native Graphify previews of managed source, config, manifest, and PDF files."""
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel

from ri.config import get_data_dir
from ri.live_pipeline import _default_env, resolve_graphify_runtime
from ri.project_intelligence import _source_bytes
from ri.project_source import _EXCLUDED_DIRS, _PRIVATE_NAMES, _is_sensitive, plain_path

_PARSERS = {
    ".sql": ("sql", "tree_sitter_sql"),
    ".tf": ("terraform", "tree_sitter_hcl"),
    ".hcl": ("terraform", "tree_sitter_hcl"),
}
_INPUT_LIMIT = 128 * 1024
_PDF_LIMIT = 1024 * 1024
_SLOT = BoundedSemaphore(1)
_WORKER = """
import json
import sys
from pathlib import Path

kind, filename = sys.argv[1:]
target = Path(filename)
if kind == "sql":
    from graphify.extractors.sql import extract_sql as extract
    result = extract(target)
elif kind == "terraform":
    from graphify.extractors.terraform import extract_terraform as extract
    result = extract(target)
elif kind == "manifest":
    from graphify.manifest_ingest import extract_package_manifest
    result = extract_package_manifest(target)
elif kind == "mcp_config":
    from graphify.mcp_ingest import extract_mcp_config
    result = extract_mcp_config(target)
elif kind == "scip":
    from graphify.scip_ingest import ingest_scip_json
    doc = json.loads(target.read_text(encoding="utf-8"))
    result = ingest_scip_json(doc, source_file=filename)
elif kind == "pdf":
    from pypdf import PdfReader
    reader = PdfReader(str(target))
    pages = [page.extract_text() or "" for page in reader.pages[:16]]
    text = "\\n\\n".join(p.strip() for p in pages if p.strip())
    print(json.dumps({
        "nodes": [],
        "edges": [],
        "text_preview": text[:8000],
        "note": f"Extracted plain text from {len(reader.pages)} PDF page(s) via native pypdf (non-authoritative text preview only).",
    }, ensure_ascii=True, allow_nan=False))
    sys.exit(0)
else:
    print('{"parse_failed":true}')
    sys.exit(0)

if result.get("error"):
    print('{"parse_failed":true}')
elif len(result.get("nodes", [])) > 500 or len(result.get("edges", [])) > 1000:
    print('{"too_large":true}')
else:
    encoded = json.dumps(
        {key: result.get(key, []) for key in ("nodes", "edges")},
        ensure_ascii=True,
        allow_nan=False,
    )
    print(encoded if len(encoded) < 196608 else '{"too_large":true}')
"""

PreviewLanguage = Literal["sql", "terraform", "manifest", "mcp_config", "scip", "pdf"]


class NativeFilePreview(BaseModel):
    representation: Literal["native_file_preview"] = "native_file_preview"
    source_path: str
    source_sha256: str
    language: PreviewLanguage
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    text_preview: str | None = None
    note: str | None = None


def capability_state() -> dict[str, bool]:
    state = {language: find_spec(grammar) is not None for language, grammar in _PARSERS.values()}
    state.update({
        "manifest": True,
        "mcp_config": True,
        "scip": True,
        "pdf": find_spec("pypdf") is not None,
    })
    return state


def _classify_preview(path: str) -> tuple[PreviewLanguage, str | None]:
    from graphify.manifest_ingest import is_package_manifest_path
    from graphify.mcp_ingest import is_mcp_config_path

    p = Path(path)
    lower = p.name.casefold()
    if p.suffix.casefold() == ".pdf":
        return "pdf", "pypdf"
    if selected := _PARSERS.get(p.suffix.casefold()):
        return selected  # type: ignore[return-value]
    if is_package_manifest_path(p):
        return "manifest", None
    if is_mcp_config_path(p) or lower in {".mcp.json", "mcp.json", "mcp_config.json"}:
        return "mcp_config", None
    if lower.endswith(".scip.json") or lower in {"scip.json", "index.scip.json", "scip_index.json"}:
        return "scip", None
    raise HTTPException(
        422,
        detail="Native preview supports SQL, Terraform/HCL, package manifests, MCP configs, SCIP JSON, and PDF files",
    )


def _read_confined_pdf(root: Path, name: str) -> bytes:
    parts = name.split("/")
    if (not all(part and part not in {".", ".."} and part.casefold() not in _EXCLUDED_DIRS for part in parts)
            or any(char in name for char in '\\:<>"|?*\x00')):
        raise HTTPException(404, detail="Source file unavailable")
    lower = Path(name).name.casefold()
    if lower in _PRIVATE_NAMES or lower.startswith(".env"):
        raise HTTPException(404, detail="Source file unavailable")
    try:
        path = plain_path(root / name)
        if not path.is_relative_to(root) or path.relative_to(root).as_posix() != name or _is_sensitive(path):
            raise HTTPException(404, detail="Source file unavailable")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise HTTPException(404, detail="Source file unavailable")
        if info.st_size > _PDF_LIMIT:
            raise HTTPException(413, detail="PDF exceeds 1 MiB preview limit")
        return path.read_bytes()
    except HTTPException:
        raise
    except (ValueError, OSError) as exc:
        raise HTTPException(404, detail="Source file unavailable") from exc


def inspect(store, project_id: str, path: str) -> NativeFilePreview:
    store.get(project_id)
    language, grammar = _classify_preview(path)
    if grammar and not find_spec(grammar):
        raise HTTPException(501, detail=f"Native {language} preview requires the Extended profile's {grammar} package")
    if store.active(project_id) or not _SLOT.acquire(blocking=False):
        raise HTTPException(409, detail="Project refresh or native preview is active")
    try:
        root = store.corpus(project_id)
        if language == "pdf":
            original = _read_confined_pdf(root, path)
        else:
            original = _source_bytes(root, path, _INPUT_LIMIT)
        resolve_graphify_runtime()
        with TemporaryDirectory(dir=get_data_dir(), prefix="native-") as temporary:
            stage = Path(temporary)
            source = stage / Path(path).name
            source.write_bytes(original)
            environment = _default_env(root)
            environment.update(PATH="", GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0")
            try:
                run = subprocess.run([sys.executable, "-I", "-B", "-c", _WORKER, language, source.name],
                                     cwd=stage, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
                                     check=False, timeout=12)
            except subprocess.TimeoutExpired as exc:
                raise HTTPException(504, detail="The native parser exceeded its operation deadline") from exc
            except OSError as exc:
                raise HTTPException(502, detail="Could not launch the native parser") from exc
            if run.returncode:
                raise HTTPException(502, detail="Could not read the anchored source with the native parser")
            try:
                graph = json.loads(run.stdout)
            except ValueError as exc:
                raise HTTPException(502, detail="The native parser returned invalid output") from exc
        if graph.get("too_large"):
            raise HTTPException(413, detail="The parsed file exceeds the native preview output limits")
        if graph.get("parse_failed"):
            raise HTTPException(422, detail="The native parser could not parse this source")
        current_bytes = _read_confined_pdf(root, path) if language == "pdf" else _source_bytes(root, path, _INPUT_LIMIT)
        if store.active(project_id) or original != current_bytes:
            raise HTTPException(409, detail="Source changed during native preview")
        for rows in (graph["nodes"], graph["edges"]):
            for row in rows:
                for field in ("source_file", "origin_file"):
                    if row.get(field):
                        row[field] = path
        default_note = (
            "Structured preview generated by native Graphify parser; never written to authoritative ledger beliefs."
            if language in {"manifest", "mcp_config", "scip"}
            else None
        )
        return NativeFilePreview(
            language=language,
            source_path=path,
            source_sha256=sha256(original).hexdigest(),
            nodes=graph["nodes"],
            edges=graph["edges"],
            text_preview=graph.get("text_preview"),
            note=graph.get("note") or default_note,
        )
    finally:
        _SLOT.release()

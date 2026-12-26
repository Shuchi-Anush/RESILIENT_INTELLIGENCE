"""Verified native incremental previews with an independent forced oracle."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from pydantic import BaseModel

from ri.adapter import Assertion
from ri.canonical_contract import detect_representation_mode
from ri.config import get_data_dir, local_workspace_path
from ri.graphify_product import GraphifyProductError, _digest, _native, _regular, _workspace
from ri.live_pipeline import (
    GRAPHIFY_OUTPUT_DIR, LiveGraphifyPipeline, _LAST_TELEMETRY_BY_GRAPH, _check_output_tree, _corpus_exclusions,
    _load_complete_snapshot, _parse_extraction_telemetry, compute_corpus_identity, run_graphify_extract,
)

_MAX_FILE_BYTES = 16 * 1024 * 1024
_MAX_WARM_BYTES = 64 * 1024 * 1024


class PreviewDifference(BaseModel):
    incremental_only: int
    forced_only: int
    semantic: int
    provenance: int


class IncrementalPreview(BaseModel):
    phase: Literal["verified_preview", "mismatch"]
    equivalent: bool
    corpus_id: str
    base_snapshot_sequence: int
    base_snapshot_hash: str
    candidate_snapshot_hash: str
    raw_graph_sha256: str
    normalized_graph_sha256: str
    forced_graph_sha256: str
    native_seconds: float
    forced_seconds: float
    native_ast_cache_hits: int | None
    forced_ast_cache_hits: int | None
    differences: PreviewDifference
    artifact_id: str


def normalize_incremental_payload(raw: dict) -> dict:
    """Adapt only the known 0.9.129 no-cluster writer's single-link schema."""
    mode = detect_representation_mode(raw)
    if mode in {"raw_edges", "raw_links"}:
        return raw
    if (
        mode != "links_unflagged"
        or raw.get("multigraph") is not False
        or type(raw.get("directed")) is not bool
        or {"edges", "communities", "community_labels"} & raw.keys()
    ):
        raise ValueError("Unexpected native incremental graph representation")
    return {**{key: value for key, value in raw.items() if key != "links"}, "edges": raw["links"]}


def _copy_warm_inputs(source: Path, destination: Path) -> None:
    """Copy only the prior raw state and native AST cache, under a fixed budget."""
    destination.mkdir(parents=True)
    inputs = [source / name for name in ("graph.json", "manifest.json", ".graphify_build_state.json")]
    ast = source / "cache/ast"
    if ast.is_dir():
        inputs.extend(path for path in ast.rglob("*") if path.is_file())
    if len(inputs) > 5_000:
        raise GraphifyProductError(413, "warm_limit", "The warm Graphify cache contains too many files")
    total = 0
    for path in inputs:
        if path.name == ".graphify_build_state.json" and not path.exists():
            continue
        size = _regular(path, _MAX_FILE_BYTES).stat().st_size
        total += size
        if total > _MAX_WARM_BYTES:
            raise GraphifyProductError(413, "warm_limit", "The warm Graphify cache exceeds the preview budget")
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def _differences(candidate: list[Assertion], reference: list[Assertion]) -> PreviewDifference:
    actual = {assertion.evidence_id: assertion for assertion in candidate}
    expected = {assertion.evidence_id: assertion for assertion in reference}
    shared = actual.keys() & expected.keys()
    return PreviewDifference(
        incremental_only=len(actual.keys() - expected.keys()), forced_only=len(expected.keys() - actual.keys()),
        semantic=sum(actual[key].semantic_key() != expected[key].semantic_key() for key in shared),
        provenance=sum(actual[key].provenance_key() != expected[key].provenance_key() for key in shared),
    )


def preview(pipeline: LiveGraphifyPipeline) -> IncrementalPreview:
    """Run the two builds in excluded staging. The ledger and active graph remain authoritative."""
    binding = pipeline.verify_ledger_compatibility()
    root = local_workspace_path(binding.corpus_root)
    identities = compute_corpus_identity(root)
    raw_dir = _check_output_tree(root / GRAPHIFY_OUTPUT_DIR)
    workspace = _workspace(root)
    # The native AST cache contains long hashed filenames. Keep scratch short
    # even when the corpus itself is several levels below the backend root.
    scratch = _workspace(get_data_dir())
    with TemporaryDirectory(dir=scratch, prefix="i-") as folder:
        stage = Path(folder)
        warm = stage / "warm" / GRAPHIFY_OUTPUT_DIR
        _copy_warm_inputs(raw_dir, warm)
        original_digest = _digest(warm / "graph.json")
        before_payload = json.loads((warm / "graph.json").read_bytes())
        if detect_representation_mode(before_payload) not in {"raw_edges", "raw_links"}:
            raise GraphifyProductError(409, "warm_graph_unusable", "A forced raw baseline is required")
        if not isinstance(json.loads((warm / "manifest.json").read_bytes()), dict):
            raise GraphifyProductError(409, "warm_manifest_unusable", "A valid raw baseline manifest is required")
        (warm / ".graphify_build.json").write_text(json.dumps({
            "excludes": _corpus_exclusions(root), "gitignore": False, "code_only": True,
        }), encoding="utf8")
        started = perf_counter()
        native = _native(["update", str(root), "--no-cluster"], stage, root,
                         timeout=60, output_dir=warm)
        native_seconds = perf_counter() - started
        if native.returncode:
            raise GraphifyProductError(502, "incremental_failed", "Native Graphify could not update the staged graph")
        raw = _regular(warm / "graph.json", _MAX_FILE_BYTES)
        normalized = stage / "normalized.json"
        normalized.write_text(json.dumps(normalize_incremental_payload(json.loads(raw.read_bytes()))), encoding="utf8")
        _, candidate = _load_complete_snapshot(root, normalized, warm / "manifest.json", identities)

        started = perf_counter()
        forced, manifest = run_graphify_extract(root, output_dir=stage / "clean" / GRAPHIFY_OUTPUT_DIR, force=True)
        forced_seconds = perf_counter() - started
        forced_hits = _LAST_TELEMETRY_BY_GRAPH.pop(str(forced), {}).get("parsed_ast_cache_hits")
        _regular(forced, _MAX_FILE_BYTES)
        _, reference = _load_complete_snapshot(root, forced, manifest, identities)
        differences = _differences(candidate, reference)
        equivalent = not any(differences.model_dump().values())
        native_hits = _parse_extraction_telemetry(native.stdout, warm / "manifest.json")["parsed_ast_cache_hits"]
        raw_hash, normalized_hash, forced_hash = (_digest(path) for path in (raw, normalized, forced))
        identity = hashlib.sha256(
            f"{binding.corpus_id}:{binding.snapshot_sequence}:{identities['snapshot_hash']}:"
            f"{original_digest}:{raw_hash}:{forced_hash}".encode()
        ).hexdigest()[:24]
        artifacts = local_workspace_path(workspace / f"incremental-{identity}")
        result = IncrementalPreview(
            phase="verified_preview" if equivalent else "mismatch", equivalent=equivalent,
            corpus_id=binding.corpus_id, base_snapshot_sequence=binding.snapshot_sequence,
            base_snapshot_hash=binding.last_snapshot_hash, candidate_snapshot_hash=identities["snapshot_hash"],
            raw_graph_sha256=raw_hash, normalized_graph_sha256=normalized_hash, forced_graph_sha256=forced_hash,
            native_seconds=round(native_seconds, 4), forced_seconds=round(forced_seconds, 4),
            native_ast_cache_hits=native_hits, forced_ast_cache_hits=forced_hits, differences=differences,
            artifact_id=artifacts.name,
        )
        if not artifacts.exists():
            publish = stage / "publish"
            publish.mkdir()
            for name, path in {
                "upstream.json": raw, "normalized.json": normalized, "forced.json": forced,
                "upstream-manifest.json": warm / "manifest.json", "forced-manifest.json": manifest,
            }.items():
                shutil.copyfile(_regular(path, _MAX_FILE_BYTES), publish / name)
            (publish / "receipt.json").write_text(result.model_dump_json(), encoding="utf8")
            publish.rename(artifacts)
        return result

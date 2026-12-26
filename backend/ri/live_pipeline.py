"""Live Graphify extraction and RI revalidation.

Connects live Graphify raw AST extraction to the RI RevalidationEngine
and BitemporalLedger:
  1. Subprocess-isolated Graphify `--code-only --no-cluster --force` execution.
  2. Canonical evidence normalization via GraphifyAdapter (`require_raw=True`).
  3. Explicit corpus, extraction-contract, and ledger identity binding (FIX-03).
  4. Strict separation between canonical raw evidence (`graphify-out/`) and
     presentation/clustered exports (`graphify-presentation/`).
  5. Explicit separation of extraction, cache-assisted AST parsing, and RI
     belief-revalidation telemetry.
"""
from __future__ import annotations

import hashlib
import importlib.metadata as _meta
import json
import os
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from threading import Lock
from typing import Any, Optional

from ri.adapter import Assertion, GraphifyAdapter
from ri.belief_dag import BeliefDAG, BitemporalLedger, LedgerBinding
from ri.canonical_contract import CANONICAL_DEPENDENCY_RELATIONS, CONTRACT_VERSION, edge_support_sites
from ri.config import local_workspace_path
from ri.revalidate import (
    CorpusBindingError,
    IncompatibleLedgerError,
    RevalidationEngine,
    RevalidationReport,
)

from runtime_identity import GRAPHIFY_VERSION

EXPECTED_GRAPHIFY_PROVIDER = "graphify"
EXPECTED_GRAPHIFY_VERSION = GRAPHIFY_VERSION
EXPECTED_AST_CACHE_SCHEMA = 71
GRAPHIFY_OUTPUT_DIR = "graphify-out"

_EXCLUDED_DIRS = (
    "graphify-out", "graphify-presentation", "archives", "workspace",
    ".git", ".venv", "__pycache__", ".pytest_cache", "node_modules",
)
_EXCLUSIONS = [f"**/{directory}/" for directory in _EXCLUDED_DIRS]
_CACHE_HIT_RE = re.compile(r"(\d+)\s+cached|AST cache:\s*(\d+)/(\d+)", re.I)
_LAST_TELEMETRY_BY_GRAPH: dict[str, dict[str, Any]] = {}
_DISCOVERY_LOCK = Lock()


class GraphifyExecutionError(RuntimeError):
    """Raised when live Graphify extraction fails or returns a non-zero exit code."""


def _require_local_graphify_output() -> None:
    configured = os.environ.get("GRAPHIFY_OUT", "").strip()
    if configured and configured != GRAPHIFY_OUTPUT_DIR:
        raise GraphifyExecutionError("RI requires the local graphify-out directory")
    from graphify.paths import GRAPHIFY_OUT
    if GRAPHIFY_OUT != GRAPHIFY_OUTPUT_DIR:
        raise GraphifyExecutionError("The loaded Graphify runtime uses an incompatible output directory")


def resolve_graphify_runtime() -> dict[str, str]:
    """Verify the active interpreter provides the pinned Graphify and cache schema."""
    if sys.version_info < (3, 11, 5):
        raise GraphifyExecutionError(
            f"Graphify {EXPECTED_GRAPHIFY_VERSION} requires Python >=3.11.5; running {sys.version}"
        )
    try:
        dist_version = _meta.version("graphifyy")
    except _meta.PackageNotFoundError as exc:
        raise GraphifyExecutionError("Required package 'graphifyy' is not installed.") from exc

    if dist_version != EXPECTED_GRAPHIFY_VERSION:
        raise GraphifyExecutionError(
            f"Expected graphifyy=={EXPECTED_GRAPHIFY_VERSION}, got {dist_version!r}."
        )

    import graphify as _graphify
    from graphify.cache import _AST_CACHE_SCHEMA

    if _AST_CACHE_SCHEMA != EXPECTED_AST_CACHE_SCHEMA:
        raise GraphifyExecutionError(f"Expected AST cache schema {EXPECTED_AST_CACHE_SCHEMA}, got {_AST_CACHE_SCHEMA}.")

    _require_local_graphify_output()
    return {
        "provider": EXPECTED_GRAPHIFY_PROVIDER,
        "version": dist_version,
        "package_file": str(Path(_graphify.__file__).resolve()),
        "python_executable": str(Path(sys.executable).resolve()),
    }


def canonical_extraction_config() -> dict[str, Any]:
    """Return the immutable extraction configuration dictionary recorded in LedgerBinding."""
    return {
        "mode": "code_only",
        "no_cluster": True,
        "force_reconcile": True,
        "no_gitignore": True,
        "excluded_directories": list(_EXCLUDED_DIRS),
        "source_selection": "graphify-detector-at-explicit-corpus-boundary",
        "require_raw": True,
        "ast_cache_schema": EXPECTED_AST_CACHE_SCHEMA,
        "dependency_relations": sorted(CANONICAL_DEPENDENCY_RELATIONS),
    }


def _corpus_key(codebase_dir: Path | str) -> tuple[Path, str]:
    root = Path(codebase_dir).resolve()
    key = root.as_posix()
    if os.name == "nt":
        key = key.casefold()
    return root, f"corpus:{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}"


def _source_path(root: Path, source: str) -> Path:
    path = root / source
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or not path.absolute().is_relative_to(root):
        raise GraphifyExecutionError(f"Source escapes the extraction corpus: {source}")
    if any(part in _EXCLUDED_DIRS for part in resolved.relative_to(root).parts):
        raise GraphifyExecutionError(f"Excluded source in canonical extraction: {source}")
    return resolved


def _corpus_exclusions(root: Path) -> list[str]:
    """Reset inherited rules, then reapply corpus-local and mandatory exclusions."""
    from graphify.detect import _load_dir_own_ignore

    rule_file = root / ".graphifyignore"
    if rule_file.exists() or rule_file.is_symlink():
        info = rule_file.lstat()
        if rule_file.is_symlink() or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise GraphifyExecutionError(f"Corpus ignore file must be local: {rule_file}")
    corpus_rules = [rule for _, rule in _load_dir_own_ignore(root, gitignore=False)]
    return ["!*", *corpus_rules, *_EXCLUSIONS]


def discover_corpus(root: Path) -> dict[str, Any]:
    """Serialize local native discovery across the process-wide stat index."""
    from graphify.detect import detect

    with _DISCOVERY_LOCK:
        return detect(root, follow_symlinks=False, google_workspace=False,
                      extra_excludes=_corpus_exclusions(root), cache_root=root, gitignore=False)


def compute_corpus_identity(codebase_dir: Path | str) -> dict[str, Any]:
    """Use the pinned producer's discovery policy and hash the selected input bytes."""
    _require_local_graphify_output()
    root, corpus_id = _corpus_key(codebase_dir)
    if not root.is_dir():
        raise GraphifyExecutionError(f"Extraction corpus is missing or inaccessible: {root}")
    _check_output_tree(root / GRAPHIFY_OUTPUT_DIR)
    # Language overrides can change extracted symbols without changing the
    # selected files or their bytes, so the active config is a snapshot input.
    rc = local_workspace_path(root / ".graphifyrc")
    if rc.exists() and (not rc.is_file() or rc.stat().st_nlink != 1):
        raise GraphifyExecutionError("The Graphify project config must be a local regular file")
    found = discover_corpus(root)
    sources = {_source_path(root, name).relative_to(root).as_posix()
               for name in found["files"].get("code", ())}
    resolution_inputs = {_source_path(root, name).relative_to(root).as_posix()
                         for name in found.get("resolution_inputs", ())}
    digests = {}
    for source in sorted(sources | resolution_inputs):
        with (root / source).open("rb") as stream:
            digests[source] = hashlib.file_digest(stream, "sha256").hexdigest()
    if rc.is_file():
        with rc.open("rb") as stream:
            digests[rc.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "corpus_id": corpus_id,
        "corpus_root": root.as_posix(),
        "snapshot_hash": hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest(),
        "code_file_count": len(sources),
        "code_files": sorted(sources),
    }


def _load_complete_snapshot(
    root: Path, graph: Path, manifest: Path, before: dict[str, Any],
) -> tuple[GraphifyAdapter, list[Assertion]]:
    """Require valid raw producer output covering the independently selected code."""
    try:
        snapshot = json.loads(graph.read_text(encoding="utf-8"))
        inventory = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(snapshot, dict) or not isinstance(inventory, dict):
            raise ValueError("graph and manifest must be JSON objects")
        nodes = snapshot.get("nodes")
        edges = snapshot.get("edges", snapshot.get("links"))
        if not isinstance(nodes, list) or not isinstance(edges, list):
            raise ValueError("raw node and relationship arrays are required")
        if any(not isinstance(n, dict) or not isinstance(n.get("id"), str) or not n["id"] for n in nodes):
            raise ValueError("malformed node in raw graph")
        if any(not isinstance(e, dict) or any(not isinstance(e.get(k), str) or not e[k]
               for k in ("source", "target", "relation")) for e in edges):
            raise ValueError("malformed relationship in raw graph")

        selected = set(before["code_files"])
        represented = set()
        for entry in chain(nodes, chain.from_iterable(edge_support_sites(edge) for edge in edges)):
            source = entry.get("source_file")
            if source:
                if not isinstance(source, str):
                    raise ValueError("invalid source attribution")
                relative = _source_path(root, source).relative_to(root).as_posix()
                if relative not in selected:
                    raise ValueError(f"graph attribution outside the discovered source set: {source}")
                represented.add(relative)

        for source in sorted(selected):
            stamp = inventory.get(source)
            if not isinstance(stamp, dict) or not stamp.get("ast_hash"):
                raise ValueError(f"missing or failed AST manifest entry: {source}")
            with (root / source).open("rb") as stream:
                checksum = hashlib.file_digest(stream, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()
            if checksum != stamp["ast_hash"]:
                raise ValueError(f"stale AST manifest entry: {source}")
            if source not in represented and stamp.get("ast_empty") is not True:
                raise ValueError(f"source omitted from raw graph without an intentional-empty stamp: {source}")

        if compute_corpus_identity(root) != before:
            raise ValueError("corpus changed during extraction")
        adapter = GraphifyAdapter(graph, manifest, require_raw=True)
        return adapter, adapter.load_payload(snapshot, inventory)
    except (OSError, TypeError, ValueError) as exc:
        raise GraphifyExecutionError(f"Incomplete or invalid Graphify snapshot: {exc}") from exc


def _default_env(codebase_dir: Optional[Path] = None) -> dict[str, str]:
    """Build a sanitized subprocess environment that resolves the pinned Graphify package."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["GRAPHIFY_OUT"] = GRAPHIFY_OUTPUT_DIR
    env["GRAPHIFY_BACKEND"] = "none"
    env["GRAPHIFY_NO_CTA"] = "1"
    env["GRAPHIFY_NO_TIPS"] = "1"
    env["GRAPHIFY_NO_AUTO_REFRESH"] = "1"
    env["GRAPHIFY_QUERY_LOG_DISABLE"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    if codebase_dir is not None:
        env["GIT_CEILING_DIRECTORIES"] = str(codebase_dir.resolve().parent)
    return env


def _parse_extraction_telemetry(stdout: str, manifest_path: Path) -> dict[str, Any]:
    cache_hits = None
    m = _CACHE_HIT_RE.search(stdout)
    if m:
        cache_hits = int(m.group(1) or m.group(2))
    tracked_files = 0
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict):
                tracked_files = sum(
                    1
                    for v in manifest.values()
                    if isinstance(v, dict) and "ast_hash" in v
                )
        except Exception:
            tracked_files = 0
    return {
        "parsed_ast_cache_hits": cache_hits,
        "manifest_tracked_files": tracked_files,
    }


def _check_output_tree(out: Path) -> Path:
    """Reject aliases before a Graphify subprocess opens project output files."""
    root = local_workspace_path(out)
    pending = [root] if root.is_dir() else []
    while pending:
        for entry in pending.pop().iterdir():
            checked = local_workspace_path(entry)
            info = checked.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.append(checked)
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Graphify output must contain only local files")
    return root


def run_graphify_extract(
    codebase_dir: Path | str,
    output_dir: Optional[Path | str] = None,
    timeout: float = 60.0,
    *,
    force: bool = False,
) -> tuple[Path, Path]:
    """Run deterministic raw Graphify extraction with `--code-only --no-cluster`."""
    resolve_graphify_runtime()
    code_path = local_workspace_path(codebase_dir)
    if not code_path.is_dir():
        raise FileNotFoundError(f"Target codebase directory does not exist: {code_path}")

    out_path = _check_output_tree(Path(output_dir) if output_dir else code_path / "graphify-out")
    cmd = [
        sys.executable,
        "-P",
        "-B",
        "-m",
        "graphify",
        "extract",
        str(code_path),
        "--code-only",
        "--no-cluster",
        "--no-gitignore",
        "--max-workers",
        "1",
    ]
    cmd.extend(f"--exclude={rule}" for rule in _corpus_exclusions(code_path))
    if force:
        cmd.append("--force")
    if output_dir:
        cmd.extend(["--out", str(out_path.parent)])

    graph_file = out_path / "graph.json"
    manifest_file = out_path / "manifest.json"
    before = graph_file.stat().st_mtime_ns if graph_file.is_file() else None
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(code_path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_default_env(code_path),
        )
    except subprocess.TimeoutExpired as exc:
        raise GraphifyExecutionError(
            f"Graphify extraction timed out after {timeout} seconds on {code_path}"
        ) from exc
    except Exception as exc:
        raise GraphifyExecutionError(f"Failed to launch Graphify subprocess: {exc}") from exc
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    if proc.returncode != 0:
        raise GraphifyExecutionError(
            f"Graphify extraction failed with exit code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout}\n"
            f"STDERR:\n{proc.stderr}"
        )

    if not graph_file.is_file() or graph_file.stat().st_mtime_ns == before or not manifest_file.is_file():
        raise GraphifyExecutionError(f"Graphify did not publish a graph and manifest in {out_path}")

    _LAST_TELEMETRY_BY_GRAPH[str(graph_file)] = {
        "command": cmd,
        "elapsed_ms": elapsed_ms,
        **_parse_extraction_telemetry(proc.stdout, manifest_file),
    }

    return graph_file, manifest_file


def run_graphify_update(
    codebase_dir: Path | str,
    timeout: float = 60.0,
    output_dir: Optional[Path | str] = None,
) -> tuple[Path, Path]:
    """Execute forced raw code-only extraction for reconciliation (`--code-only --no-cluster --force`).

    Always enforces `--code-only --no-cluster --force` because the pinned Graphify
    non-force incremental runs drop cross-file Python `uses [INFERRED]` edges
    (`extract.py:14369`) while serving per-file AST cache hits.
    """
    return run_graphify_extract(
        codebase_dir,
        output_dir=output_dir,
        timeout=timeout,
        force=True,
    )


def run_graphify_presentation_export(
    codebase_dir: Path | str,
    presentation_dir: Optional[Path | str] = None,
    *,
    canonical_dir: Optional[Path | str] = None,
    timeout: float = 90.0,
) -> dict[str, Path]:
    """Generate clustered Graphify visualization/report artifacts strictly outside canonical graphify-out/."""
    resolve_graphify_runtime()
    code_path = local_workspace_path(codebase_dir)
    if not code_path.is_dir():
        raise FileNotFoundError(f"Target codebase directory does not exist: {code_path}")

    canon_out = Path(canonical_dir).resolve() if canonical_dir else (code_path / "graphify-out").resolve()
    pres_parent = (
        local_workspace_path(presentation_dir)
        if presentation_dir
        else local_workspace_path(code_path / "graphify-presentation")
    )
    pres_out = _check_output_tree(pres_parent / "graphify-out")

    if pres_out.is_relative_to(canon_out) or canon_out.is_relative_to(pres_out):
        raise ValueError(
            f"Presentation output path ({pres_out}) must not target or overwrite "
            f"canonical evidence directory ({canon_out})."
        )

    pres_parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-P",
        "-B",
        "-m",
        "graphify",
        "extract",
        str(code_path),
        "--code-only",
        "--no-gitignore",
        "--force",
        "--no-label",
        "--max-workers",
        "1",
        "--out",
        str(pres_parent),
    ]
    cmd.extend(f"--exclude={rule}" for rule in _corpus_exclusions(code_path))
    proc = subprocess.run(
        cmd,
        cwd=str(code_path),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=_default_env(code_path),
    )
    if proc.returncode != 0:
        raise GraphifyExecutionError(
            f"Graphify presentation export failed with exit code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout}\n"
            f"STDERR:\n{proc.stderr}"
        )

    cluster_cmd = [
        sys.executable,
        "-P",
        "-B",
        "-m",
        "graphify",
        "cluster-only",
        str(pres_parent),
    ]
    proc_cluster = subprocess.run(
        cluster_cmd,
        cwd=str(pres_parent),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=_default_env(code_path),
    )
    if proc_cluster.returncode != 0:
        raise GraphifyExecutionError(
            f"Graphify presentation cluster-only failed with exit code {proc_cluster.returncode}:\n"
            f"STDOUT:\n{proc_cluster.stdout}\n"
            f"STDERR:\n{proc_cluster.stderr}"
        )

    html_page = pres_out / "graph.html"
    if html_page.is_file() and not html_page.is_symlink() and html_page.stat().st_nlink == 1:
        html_text = html_page.read_text(encoding="utf8")
        html_text = re.sub(r"<title>[^<]*</title>", "<title>RI Repository Visualization</title>",
                           html_text, count=1, flags=re.I)
        html_page.write_text(html_text, encoding="utf8", newline="\n")
    report = pres_out / "GRAPH_REPORT.md"
    if report.is_file() and not report.is_symlink() and report.stat().st_nlink == 1:
        lines = report.read_text(encoding="utf8").splitlines(keepends=True)
        for index, line in enumerate(lines):
            if line.startswith("# Graph Report - graphify-presentation"):
                lines[index] = line.replace("# Graph Report - graphify-presentation", "# Architecture Report", 1)
            elif "thin communities" in line and "run `graphify query`" in line:
                lines[index] = line.replace("run `graphify query`", "use Explore")
            elif line.startswith("- Extraction:") and "INFERRED" in line:
                lines[index] = line.rstrip() + "\n\nCounts describe structural edges in this view. RI records normalized assertions separately.\n"
            elif line.startswith("## God Nodes ("):
                lines[index] = "## Architectural Hubs\n"
            elif line.startswith("  _") and " INFERRED edges - model-reasoned connections" in line:
                lines[index] = line.replace("model-reasoned connections", "structurally inferred connections")
        report.write_text("".join(lines), encoding="utf8", newline="\n")

    artifacts: dict[str, Path] = {"presentation_dir": pres_out}
    for key, fname in (
        ("clustered_graph", "graph.json"),
        ("manifest", "manifest.json"),
        ("html", "graph.html"),
        ("report", "GRAPH_REPORT.md"),
    ):
        p = pres_out / fname
        if p.exists():
            artifacts[key] = p
    return artifacts


@dataclass
class LiveReconciliationReport:
    """Structured machine-readable report summarizing a live extraction reconciliation."""

    codebase_path: str
    changed_file: Optional[str]
    baseline_assertion_count: int
    updated_assertion_count: int
    revalidation_report: RevalidationReport
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "codebase_path": self.codebase_path,
            "changed_file": self.changed_file,
            "baseline_assertion_count": self.baseline_assertion_count,
            "updated_assertion_count": self.updated_assertion_count,
            "revalidation": {
                "total_beliefs": self.revalidation_report.total_beliefs,
                "revalidated_count": self.revalidation_report.revalidated_count,
                "invalidated_count": self.revalidation_report.invalidated_count,
                "added_count": self.revalidation_report.added_count,
                "provenance_updated_count": self.revalidation_report.provenance_updated_count,
                "avoided_count": self.revalidation_report.avoided_count,
                "revalidation_ratio": self.revalidation_report.revalidation_ratio,
                "affected_belief_ids": sorted(self.revalidation_report.affected_belief_ids),
                "unaffected_belief_ids": sorted(self.revalidation_report.unaffected_belief_ids),
                "provenance_updated_belief_ids": sorted(
                    self.revalidation_report.provenance_updated_belief_ids
                ),
                "detail": self.revalidation_report.detail,
            },
            "metadata": self.metadata,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)


class LiveGraphifyPipeline:
    """End-to-end integration coordinator between the pinned Graphify and RI."""

    def __init__(
        self,
        codebase_path: Path | str,
        engine: Optional[RevalidationEngine] = None,
        ledger: Optional[BitemporalLedger] = None,
        dag: Optional[BeliefDAG] = None,
    ) -> None:
        self.codebase_path = Path(codebase_path).resolve()
        if engine is not None:
            if (ledger is not None and ledger is not engine._ledger) or (dag is not None and dag is not engine._dag):
                raise ValueError("The live pipeline and engine must use the same ledger and DAG")
            ledger, dag = engine._ledger, engine._dag
        self.ledger = ledger if ledger is not None else BitemporalLedger()
        self.dag = dag if dag is not None else BeliefDAG()
        self.engine = (
            engine
            if engine is not None
            else RevalidationEngine(self.dag, self.ledger)
        )
        self.current_adapter: Optional[GraphifyAdapter] = None
        self._graph_path: Optional[Path] = None
        self._manifest_path: Optional[Path] = None
        self._last_bootstrap_metadata: dict[str, Any] = {}

    def _expected_binding(self, snapshot_hash: str) -> LedgerBinding:
        runtime = resolve_graphify_runtime()
        root, corpus_id = _corpus_key(self.codebase_path)
        return LedgerBinding(
            corpus_id=corpus_id,
            corpus_root=root.as_posix(),
            extractor_provider=runtime["provider"],
            extractor_version=runtime["version"],
            contract_version=CONTRACT_VERSION,
            extraction_config=canonical_extraction_config(),
            bootstrap_snapshot_hash=snapshot_hash,
            last_snapshot_hash=snapshot_hash,
            snapshot_sequence=1,
        )

    def verify_ledger_compatibility(self) -> LedgerBinding:
        """Verify that the ledger is canonical, bound to this corpus, and contract-compatible."""
        if self.ledger.is_legacy_unbound_historical():
            raise IncompatibleLedgerError(
                "Historical ledger lacks corpus/contract binding (pre-0.9.129 schema). "
                "Reconstruct a fresh ledger instead of reconciling across Graphify versions."
            )
        binding = self.ledger.get_binding()
        if binding is None:
            if self.ledger.current_beliefs():
                raise IncompatibleLedgerError(
                    "Ledger contains active beliefs without a persisted corpus/contract binding; "
                    "refusing unverified reconciliation."
                )
            raise CorpusBindingError(
                "Ledger has not been bootstrapped with a corpus binding yet."
            )

        runtime = resolve_graphify_runtime()
        root, corpus_id = _corpus_key(self.codebase_path)
        expected_cfg = canonical_extraction_config()

        if binding.extractor_provider != runtime["provider"] or binding.extractor_version != runtime["version"]:
            raise IncompatibleLedgerError(
                f"Ledger extractor mismatch: ledger bound to {binding.extractor_provider}=={binding.extractor_version}, "
                f"runtime is {runtime['provider']}=={runtime['version']}."
            )
        if binding.contract_version != CONTRACT_VERSION:
            raise IncompatibleLedgerError(
                f"Canonical contract mismatch: ledger bound to {binding.contract_version!r}, "
                f"runtime expects {CONTRACT_VERSION!r}."
            )
        if binding.extraction_config != expected_cfg:
            raise IncompatibleLedgerError(
                f"Extraction config mismatch: ledger bound to {binding.extraction_config}, "
                f"runtime expects {expected_cfg}."
            )
        if binding.corpus_id != corpus_id or Path(binding.corpus_root) != root:
            raise CorpusBindingError(
                f"Corpus mismatch: ledger is bound to '{binding.corpus_root}' ({binding.corpus_id}), "
                f"refusing operation for '{root}' ({corpus_id})."
            )
        return binding

    def bootstrap(
        self, timeout: float = 60.0, *, valid_time: str | None = None,
        valid_to: str | None = None,
    ) -> list[Assertion]:
        """Extract a raw baseline, bind the corpus and bootstrap RI."""
        with self.ledger.state_operation():
            if self.ledger.is_legacy_unbound_historical():
                raise IncompatibleLedgerError(
                    "Cannot bootstrap onto an incompatible historical ledger lacking canonical binding."
                )
            existing_binding = self.ledger.get_binding()
            if existing_binding is not None:
                raise CorpusBindingError(
                    f"Ledger is already bound to corpus '{existing_binding.corpus_root}'; "
                    "reconcile against the bound corpus or initialize a fresh ledger."
                )

            identity = compute_corpus_identity(self.codebase_path)
            t_ext0 = time.perf_counter()
            graph_file, manifest_file = run_graphify_extract(
                self.codebase_path,
                timeout=timeout,
                force=True,
            )
            ext_ms = round((time.perf_counter() - t_ext0) * 1000.0, 3)
            telemetry = _LAST_TELEMETRY_BY_GRAPH.get(str(graph_file), {})
            if not telemetry:
                telemetry = {"elapsed_ms": ext_ms, **_parse_extraction_telemetry("", manifest_file)}

            t_norm0 = time.perf_counter()
            adapter, assertions = _load_complete_snapshot(self.codebase_path, graph_file, manifest_file, identity)
            norm_ms = round((time.perf_counter() - t_norm0) * 1000.0, 3)

            binding = self._expected_binding(identity["snapshot_hash"])
            t_eng0 = time.perf_counter()
            self.engine.bootstrap(assertions, valid_time, valid_to=valid_to, binding=binding)
            self._graph_path, self._manifest_path = graph_file, manifest_file
            self.current_adapter = adapter
            eng_ms = round((time.perf_counter() - t_eng0) * 1000.0, 3)

            self._last_bootstrap_metadata = {
                "extraction_stage": "full_raw_cold",
                "corpus_binding": self.ledger.get_binding().to_dict(),
                "representation_mode": adapter.representation_mode,
                "stage_timings_ms": {
                    "graphify_extract_ms": telemetry.get("elapsed_ms"),
                    "adapter_normalize_ms": norm_ms,
                    "belief_bootstrap_ms": eng_ms,
                },
                "ast_cache_summary": {
                    "parsed_ast_cache_hits": telemetry.get("parsed_ast_cache_hits"),
                    "manifest_tracked_files": telemetry.get("manifest_tracked_files"),
                },
            }
            return assertions

    def reconcile_live(
        self,
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
        timeout: float = 60.0,
        *,
        valid_to: str | None = None,
    ) -> LiveReconciliationReport:
        """Run forced raw extraction, verify the binding and reconcile."""
        with self.ledger.state_operation():
            binding_before = self.verify_ledger_compatibility()
            identity = compute_corpus_identity(self.codebase_path)
            baseline_count = len(self.engine.current_assertions)

            t_upd0 = time.perf_counter()
            graph_file, manifest_file = run_graphify_update(
                self.codebase_path,
                timeout=timeout,
            )
            upd_ms = round((time.perf_counter() - t_upd0) * 1000.0, 3)
            telemetry = _LAST_TELEMETRY_BY_GRAPH.get(str(graph_file), {})
            if not telemetry:
                telemetry = {"elapsed_ms": upd_ms, **_parse_extraction_telemetry("", manifest_file)}

            t_norm0 = time.perf_counter()
            new_adapter, new_assertions = _load_complete_snapshot(
                self.codebase_path, graph_file, manifest_file, identity,
            )
            norm_ms = round((time.perf_counter() - t_norm0) * 1000.0, 3)

            t_reval0 = time.perf_counter()
            report = self.engine.reconcile_evidence(
                new_assertions,
                changed_file=changed_file,
                valid_time=valid_time,
                valid_to=valid_to,
                expected_binding=binding_before,
                snapshot_hash=identity["snapshot_hash"],
            )
            self._graph_path, self._manifest_path = graph_file, manifest_file
            self.current_adapter = new_adapter
            binding_after = self.ledger.get_binding() or binding_before
            reval_ms = round((time.perf_counter() - t_reval0) * 1000.0, 3)

            return LiveReconciliationReport(
                codebase_path=str(self.codebase_path),
                changed_file=changed_file,
                baseline_assertion_count=baseline_count,
                updated_assertion_count=len(self.engine.current_assertions),
                revalidation_report=report,
                metadata={
                    "graph_path": str(graph_file),
                    "manifest_path": str(manifest_file),
                    "last_system_time": self.engine.last_system_time,
                    "extraction_stage": "cache_assisted_raw_force",
                    "representation_mode": new_adapter.representation_mode,
                    "corpus_binding": binding_after.to_dict(),
                    "stage_timings_ms": {
                        "graphify_extract_ms": telemetry.get("elapsed_ms"),
                        "adapter_normalize_ms": norm_ms,
                        "belief_revalidation_ms": reval_ms,
                    },
                    "ast_cache_summary": {
                        "parsed_ast_cache_hits": telemetry.get("parsed_ast_cache_hits"),
                        "manifest_tracked_files": telemetry.get("manifest_tracked_files"),
                    },
                },
            )

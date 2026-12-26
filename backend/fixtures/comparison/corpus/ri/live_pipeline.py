"""ri/live_pipeline.py — Live Graphify Extraction & Revalidation Pipeline

Connects live Graphify AST extraction to the RI RevalidationEngine and
BitemporalLedger, allowing code changes to flow through:
  1. Subprocess-isolated Graphify AST extraction.
  2. Structural assertion loading via GraphifyAdapter.
  3. Belief reconciliation via RevalidationEngine.
  4. Durable bitemporal ledger persistence.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from ri.adapter import Assertion, GraphifyAdapter
from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.revalidate import RevalidationEngine, RevalidationReport


class GraphifyExecutionError(RuntimeError):
    """Raised when live Graphify extraction fails or returns a non-zero exit code."""


def _default_env() -> dict[str, str]:
    """Build environment variables ensuring proper Python module resolution."""
    env = os.environ.copy()
    root_dir = Path(__file__).resolve().parent.parent
    graphify_pkg_dir = root_dir / "graphify"

    # Prepend graphify package directory BEFORE root_dir in PYTHONPATH
    # so that 'import graphify' and 'from graphify.build import ...'
    # resolve directly to the real package and are not shadowed by root dir.
    existing_pythonpath = env.get("PYTHONPATH", "")
    paths = [str(graphify_pkg_dir), str(root_dir)]
    if existing_pythonpath:
        paths.append(existing_pythonpath)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def run_graphify_extract(
    codebase_dir: Path | str,
    output_dir: Optional[Path | str] = None,
    timeout: float = 60.0,
) -> tuple[Path, Path]:
    """Execute live Graphify AST extraction (`graphify extract --code-only --no-cluster`).

    Parameters
    ----------
    codebase_dir : Path to the target codebase to scan.
    output_dir   : Optional output directory (default: <codebase_dir>/graphify-out).
    timeout      : Maximum time in seconds to wait for extraction.

    Returns
    -------
    (graph_path, manifest_path) tuple of generated paths.
    """
    code_path = Path(codebase_dir).resolve()
    if not code_path.exists():
        raise FileNotFoundError(f"Target codebase directory does not exist: {code_path}")

    out_path = Path(output_dir).resolve() if output_dir else (code_path / "graphify-out")
    cmd = [
        sys.executable,
        "-m",
        "graphify",
        "extract",
        str(code_path),
        "--code-only",
        "--no-cluster",
    ]
    if output_dir:
        cmd.extend(["--out", str(out_path.parent)])

    root_dir = Path(__file__).resolve().parent.parent
    graphify_pkg_dir = root_dir / "graphify"

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(graphify_pkg_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_default_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise GraphifyExecutionError(
            f"Graphify extraction timed out after {timeout} seconds on {code_path}"
        ) from exc
    except Exception as exc:
        raise GraphifyExecutionError(f"Failed to launch Graphify subprocess: {exc}") from exc

    if proc.returncode != 0:
        raise GraphifyExecutionError(
            f"Graphify extraction failed with exit code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout}\n"
            f"STDERR:\n{proc.stderr}"
        )

    graph_file = out_path / "graph.json"
    manifest_file = out_path / "manifest.json"

    if not graph_file.exists():
        raise GraphifyExecutionError(
            f"Graphify extraction succeeded (exit 0) but {graph_file} was not created."
        )

    return graph_file, manifest_file


def run_graphify_update(
    codebase_dir: Path | str,
    timeout: float = 60.0,
) -> tuple[Path, Path]:
    """Execute live Graphify update (`graphify update <path> --force`).

    Re-extracts code AST, preserves unchanged nodes, and updates graph.json
    and manifest.json.

    Parameters
    ----------
    codebase_dir : Path to the target codebase.
    timeout      : Maximum time in seconds to wait.

    Returns
    -------
    (graph_path, manifest_path) tuple of updated paths.
    """
    code_path = Path(codebase_dir).resolve()
    if not code_path.exists():
        raise FileNotFoundError(f"Target codebase directory does not exist: {code_path}")

    out_path = code_path / "graphify-out"
    cmd = [
        sys.executable,
        "-m",
        "graphify",
        "update",
        str(code_path),
        "--force",
    ]

    root_dir = Path(__file__).resolve().parent.parent
    graphify_pkg_dir = root_dir / "graphify"

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(graphify_pkg_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_default_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise GraphifyExecutionError(
            f"Graphify update timed out after {timeout} seconds on {code_path}"
        ) from exc
    except Exception as exc:
        raise GraphifyExecutionError(f"Failed to launch Graphify update: {exc}") from exc

    if proc.returncode != 0:
        raise GraphifyExecutionError(
            f"Graphify update failed with exit code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout}\n"
            f"STDERR:\n{proc.stderr}"
        )

    graph_file = out_path / "graph.json"
    manifest_file = out_path / "manifest.json"

    if not graph_file.exists():
        raise GraphifyExecutionError(
            f"Graphify update completed but {graph_file} was not found."
        )

    return graph_file, manifest_file


@dataclass
class LiveReconciliationReport:
    """Structured machine-readable report summarizing a live extraction reconciliation.

    Attributes
    ----------
    codebase_path            : Absolute path to the analyzed codebase
    changed_file             : Source file whose change triggered revalidation
    baseline_assertion_count : Total assertions held before update
    updated_assertion_count  : Total assertions held after update
    revalidation_report      : Inner RevalidationReport from RevalidationEngine
    metadata                 : Additional execution details (durations, timestamps, etc.)
    """

    codebase_path: str
    changed_file: Optional[str]
    baseline_assertion_count: int
    updated_assertion_count: int
    revalidation_report: RevalidationReport
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return machine-readable dictionary representation."""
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
                "avoided_count": self.revalidation_report.avoided_count,
                "revalidation_ratio": self.revalidation_report.revalidation_ratio,
                "affected_belief_ids": sorted(self.revalidation_report.affected_belief_ids),
                "unaffected_belief_ids": sorted(self.revalidation_report.unaffected_belief_ids),
                "detail": self.revalidation_report.detail,
            },
            "metadata": self.metadata,
        }

    def to_json(self, indent: int = 2) -> str:
        """Return formatted JSON string."""
        return json.dumps(self.to_dict(), indent=indent)


class LiveGraphifyPipeline:
    """End-to-end integration coordinator between live Graphify extraction and RI.

    Manages:
      1. Baseline extraction and ledger bootstrapping.
      2. Re-extraction on source modifications.
      3. Evidence diffing and targeted DAG revalidation.
      4. Bitemporal ledger updates.
    """

    def __init__(
        self,
        codebase_path: Path | str,
        engine: Optional[RevalidationEngine] = None,
        ledger: Optional[BitemporalLedger] = None,
        dag: Optional[BeliefDAG] = None,
    ) -> None:
        self.codebase_path = Path(codebase_path).resolve()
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

    def bootstrap(self, timeout: float = 60.0) -> list[Assertion]:
        """Execute baseline Graphify extraction and bootstrap RI state.

        Returns
        -------
        list[Assertion] extracted from the baseline codebase.
        """
        graph_file, manifest_file = run_graphify_extract(
            self.codebase_path, timeout=timeout
        )
        self._graph_path = graph_file
        self._manifest_path = manifest_file

        adapter = GraphifyAdapter(graph_file, manifest_file)
        assertions = adapter.load()
        self.current_adapter = adapter

        self.engine.bootstrap(assertions)
        return assertions

    def reconcile_live(
        self,
        changed_file: Optional[str] = None,
        valid_time: Optional[str] = None,
        timeout: float = 60.0,
    ) -> LiveReconciliationReport:
        """Run live Graphify update and reconcile resulting assertions.

        Parameters
        ----------
        changed_file : Optional filename filter for scoped revalidation.
        valid_time   : Optional valid-time ISO string for belief records.
        timeout      : Subprocess timeout in seconds.

        Returns
        -------
        LiveReconciliationReport containing exact affected/avoided counts and detail.
        """
        baseline_count = len(self.engine.current_assertions)

        # Run live update
        graph_file, manifest_file = run_graphify_update(
            self.codebase_path, timeout=timeout
        )
        self._graph_path = graph_file
        self._manifest_path = manifest_file

        new_adapter = GraphifyAdapter(graph_file, manifest_file)
        new_assertions = new_adapter.load()
        self.current_adapter = new_adapter

        # Run RI revalidation
        report = self.engine.revalidate(
            changed_file or "global",
            new_assertions,
            valid_time=valid_time,
        )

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
            },
        )

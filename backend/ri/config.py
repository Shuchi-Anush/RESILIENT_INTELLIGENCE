"""ri/config.py — Configuration and Persistence Factory for Resilient Intelligence

Provides environment-aware configuration for persistent storage, codebase defaults,
safe workspace initialization, and engine restoration across application restarts.
"""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.revalidate import IncompatibleLedgerError, RevalidationEngine

# Candidate project root is two levels up from this file
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent

# Default persistent data directory: <workspace_root>/data
DEFAULT_DATA_DIR = WORKSPACE_ROOT / "runtime" / "data"

# Default baseline corpus directory for initial live extraction
DEFAULT_CORPUS_DIR = WORKSPACE_ROOT / "graphify-runtime-recon" / "corpus"


def local_workspace_path(value: Path | str) -> Path:
    """Confine product ledgers and extraction writes to this backend."""
    candidate = Path(value)
    path = Path(os.path.abspath(candidate if candidate.is_absolute() else WORKSPACE_ROOT / candidate))
    boundary = WORKSPACE_ROOT
    if override := os.environ.get("RI_VERIFICATION_ROOT"):
        candidate_root = Path(override).resolve()
        if WORKSPACE_ROOT.is_relative_to(candidate_root) and (candidate_root / "boot.py").is_file() and (candidate_root / "uv.lock").is_file():
            boundary = candidate_root
    if path == boundary or not path.is_relative_to(boundary):
        raise ValueError("Path must be inside the product backend")
    for part in (path, *path.parents):
        if part == boundary:
            break
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Linked runtime paths are unsupported")
    return path


def _configured_ledger(db_path: Path | str | None) -> BitemporalLedger:
    url = os.environ.get("RI_DATABASE_URL") if db_path is None else None
    if url:
        parsed = urlsplit(url)
        if parsed.scheme == "postgresql":
            if parsed.hostname not in {"127.0.0.1", "::1", "localhost"} or not parsed.path.strip("/") or parsed.query or parsed.fragment:
                raise ValueError("PostgreSQL requires a dedicated loopback database URL")
            from ri.postgres_ledger import PostgresLedger
            return PostgresLedger(url)
        if parsed.scheme != "sqlite" or parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("RI_DATABASE_URL must use postgresql:// or sqlite:///")
        db_path = unquote(url.removeprefix("sqlite:///"))
    target = db_path if db_path is not None else get_db_path()
    if target == ":memory:":
        return BitemporalLedger(target)
    target = local_workspace_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    return BitemporalLedger(target)


def get_data_dir() -> Path:
    """Return the configured data directory, creating it if necessary."""
    data_dir_env = os.environ.get("RI_DATA_DIR")
    path = local_workspace_path(data_dir_env or DEFAULT_DATA_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_db_path() -> Path:
    """Return the configured persistent SQLite database path."""
    db_path_env = os.environ.get("RI_DATABASE_PATH")
    if db_path_env:
        path = local_workspace_path(db_path_env)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    data_dir = get_data_dir()
    return local_workspace_path(data_dir / "ri_ledger.db")


def get_default_codebase_dir() -> Path:
    """Return the default codebase path for live extraction without destructive deletes."""
    codebase_env = os.environ.get("RI_CODEBASE_PATH")
    if codebase_env:
        return local_workspace_path(codebase_env)

    working_dir = local_workspace_path(get_data_dir() / "codebase")
    if not working_dir.exists():
        shutil.copytree(DEFAULT_CORPUS_DIR, working_dir)
    elif not any(working_dir.iterdir()):
        # Populate only an empty managed codebase directory; never rmtree non-empty user data.
        for item in DEFAULT_CORPUS_DIR.iterdir():
            dst = working_dir / item.name
            if item.is_file():
                shutil.copy2(item, dst)
    return working_dir


def init_engine(
    db_path: Optional[Path | str] = None,
) -> tuple[RevalidationEngine, BitemporalLedger, BeliefDAG]:
    """Initialize or restore an RI engine from the selected ledger."""
    ledger = _configured_ledger(db_path)
    target_path = ledger._db_path
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)

    if ledger.is_legacy_unbound_historical():
        ledger.close()
        raise IncompatibleLedgerError(
            f"Ledger '{target_path}' uses an incompatible historical schema without "
            "canonical corpus/contract binding. Reconstruct a fresh ledger instead of "
            "reconciling across Graphify versions."
        )

    try:
        engine.load_from_ledger()
        if (binding := ledger.get_binding()) is not None:
            from ri.live_pipeline import LiveGraphifyPipeline

            LiveGraphifyPipeline(local_workspace_path(binding.corpus_root), engine=engine).verify_ledger_compatibility()
    except BaseException:
        ledger.close()
        raise

    return engine, ledger, dag

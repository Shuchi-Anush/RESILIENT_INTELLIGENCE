"""ri/config.py — Configuration and Persistence Factory for Resilient Intelligence

Provides environment-aware configuration for persistent storage, codebase defaults,
and engine initialization across application restarts.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.revalidate import RevalidationEngine

# Workspace root is two levels up from this file
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent

# Default persistent data directory: <workspace_root>/data
DEFAULT_DATA_DIR = WORKSPACE_ROOT / "data"

# Default baseline corpus directory for initial live extraction
DEFAULT_CORPUS_DIR = WORKSPACE_ROOT / "graphify-runtime-recon" / "corpus"


def get_data_dir() -> Path:
    """Return the configured data directory, creating it if necessary."""
    data_dir_env = os.environ.get("RI_DATA_DIR")
    path = Path(data_dir_env).resolve() if data_dir_env else DEFAULT_DATA_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_db_path() -> Path:
    """Return the configured persistent SQLite database path."""
    db_path_env = os.environ.get("RI_DATABASE_PATH")
    if db_path_env:
        path = Path(db_path_env).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    data_dir = get_data_dir()
    return data_dir / "ri_ledger.db"


def get_default_codebase_dir() -> Path:
    """Return the default codebase path for live extraction.

    Maintains an isolated working copy in data/codebase so that live mutations
    and interactive scenario demonstrations never modify the pristine template corpus.
    """
    codebase_env = os.environ.get("RI_CODEBASE_PATH")
    if codebase_env:
        return Path(codebase_env).resolve()

    working_dir = get_data_dir() / "codebase"
    if not (working_dir / "sample.py").exists():
        import shutil
        if working_dir.exists():
            shutil.rmtree(working_dir)
        shutil.copytree(DEFAULT_CORPUS_DIR, working_dir)
    return working_dir


def init_engine(
    db_path: Optional[Path | str] = None,
) -> tuple[RevalidationEngine, BitemporalLedger, BeliefDAG]:
    """Initialize or restore an RI engine from persistent SQLite storage.

    Parameters
    ----------
    db_path : Optional path to SQLite file. If None, uses get_db_path().
              Use ':memory:' for isolated ephemeral tests.

    Returns
    -------
    (engine, ledger, dag) tuple. If the database already contains records,
    in-memory DAG and assertions are automatically restored via load_from_ledger().
    """
    target_path = db_path if db_path is not None else get_db_path()
    ledger = BitemporalLedger(target_path)
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)

    # If persistent ledger has pre-existing records, rehydrate in-memory state
    if ledger.current_beliefs():
        engine.load_from_ledger()

    return engine, ledger, dag

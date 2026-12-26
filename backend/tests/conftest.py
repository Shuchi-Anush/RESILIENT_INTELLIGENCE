"""Isolated pytest fixtures and runtime boundary guards for RI-RECOVERY-006A."""
from __future__ import annotations

import os
import pathlib
import pytest

from runtime_identity import qualified_site, verify_graphify

_CANDIDATE_ROOT = pathlib.Path(__file__).resolve().parent.parent


def pytest_configure(config: pytest.Config) -> None:
    """Enforce isolated Python/Graphify/RI resolution and mutable data confinement."""
    verify_graphify(qualified_site())
    test_data_dir = _CANDIDATE_ROOT / "tmp" / "test_data"
    os.environ.setdefault("RI_DATA_DIR", str(test_data_dir))
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"

    import ri

    assert pathlib.Path(ri.__file__).resolve().parent == (_CANDIDATE_ROOT / "ri").resolve()

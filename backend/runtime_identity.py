"""Operational identity shared by the RI launcher and verification entry points."""
import importlib.metadata
from pathlib import Path
import sys

PYTHON_VERSION = (3, 12, 16)
PYTHON_BASE = Path("D:/Python312/python.exe")
GRAPHIFY_VERSION = "0.9.133"
EXTENDED_IMPORTS = ("mcp", "matplotlib", "pypdf", "tree_sitter_sql", "tree_sitter_hcl", "watchdog")


def qualified_site() -> Path:
    """Resolve the selected venv even when the caller uses CPython 3.12 with -S."""
    executable = Path(sys.executable)
    prefix = executable.parent.parent
    if (
        sys.implementation.name != "cpython"
        or sys.version_info[:3] != PYTHON_VERSION
        or Path(sys._base_executable).resolve() != PYTHON_BASE.resolve()
        or executable.parent.name != "Scripts"
        or not (prefix / "pyvenv.cfg").is_file()
    ):
        raise RuntimeError(f"Select a qualified CPython 3.12.16 venv based on {PYTHON_BASE}: {executable}")
    return (prefix / "Lib/site-packages").resolve(strict=True)


def verify_graphify(site: Path) -> Path:
    import graphify

    package = Path(graphify.__file__).resolve()
    if (
        package.parent != site / "graphify"
        or importlib.metadata.version("graphifyy") != GRAPHIFY_VERSION
    ):
        raise RuntimeError(f"Expected Graphify {GRAPHIFY_VERSION} installed in {site}, found {package}")
    return package

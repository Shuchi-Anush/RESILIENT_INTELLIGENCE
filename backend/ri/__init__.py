"""RESILIENT INTELLIGENCE — Codebase Intelligence Subsystem.

This package implements the RI semantic intelligence layer over
Graphify's structural code substrate. It provides:

  - GraphifyAdapter      : bridges Graphify graph.json to RI assertions
  - BeliefDAG            : explicit belief-dependency tracking
  - RevalidationEngine   : targeted revalidation when evidence changes

Design constraint: this package has zero imports from graphify internal
modules. It consumes only the two public functions that reconnaissance
established are stable API surface:

  from graphify.affected import load_graph, affected_nodes

All RI persistence (bitemporal belief ledger) uses Python stdlib sqlite3.
No external dependencies are introduced.
"""

from pathlib import Path as _Path
import tomllib as _tomllib

__version__ = _tomllib.loads((_Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

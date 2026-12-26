"""ri/belief_dag.py — BeliefDAG and Bitemporal Belief Ledger

A belief is a higher-level interpretation built from one or more RI
Assertions (evidence) or derived from prior beliefs. This module implements:

  - Belief dataclass       : a single belief with temporal envelope
  - BeliefDAG              : in-memory directed acyclic graph that tracks
                             both direct evidence-to-belief dependencies and
                             derived belief-to-belief dependencies
  - BitemporalLedger       : sqlite3-backed store for all belief versions,
                             using valid-time and system-time bitemporality
                             and structured current-assertion storage

Bitemporal invariant (matches spec in docs/RESILIENT_INTELLIGENCE_PRE_IMPLEMENTATION_SPEC.md)
-------------------------------------------------------------------------------------------
  valid_from  : ISO-8601 UTC datetime — when the belief held in the world
  valid_to    : ISO-8601 UTC datetime or None (open interval)
  system_from : ISO-8601 UTC datetime — when RI recorded this version
  system_to   : ISO-8601 UTC datetime or None (open interval, current version)

Uniqueness rule
---------------
  For a given belief_id, there is at most one open system-time record
  (system_to IS NULL). This is enforced by a partial unique index in SQLite.
  Closing a belief sets system_to on the existing open record.

Assertions table note
---------------------
  The `assertions` table stores the CURRENT active assertions only.
  It maintains the active evidence base needed for diffing during reconciliation
  and for state reconstruction upon cold restart.
  It does NOT maintain a historical or bitemporal record of past retracted assertions.
  Historical point-in-time reconstruction is provided at the belief layer by
  `beliefs(belief_id, valid_from, system_from, ...)` in BitemporalLedger.
"""
from __future__ import annotations

import contextlib
import json as _json
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from ri.adapter import Assertion


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Belief:
    """A higher-level claim derived from one or more evidence Assertions
    or derived from other beliefs.

    Attributes
    ----------
    belief_id         : stable identifier, e.g. "component:sample_inventoryservice"
    description       : human-readable statement of the belief
    confidence        : float in [0.0, 1.0]; starts at 1.0 for AST-extracted evidence
    evidence_ids      : frozenset of Assertion.evidence_id values directly backing this belief
    valid_from        : when this belief first held in the world (UTC ISO string)
    valid_to          : when this belief expired (None = still holds)
    system_from       : when RI first asserted this belief version
    system_to         : when RI closed this belief version (None = current)
    status            : "CURRENT" | "STALE" | "INVALIDATED"
    parent_belief_ids : frozenset of parent belief_ids for derived beliefs
    """

    belief_id: str
    description: str
    confidence: float
    evidence_ids: frozenset[str] = field(default_factory=frozenset)
    valid_from: str = ""
    valid_to: Optional[str] = None
    system_from: Optional[str] = None
    system_to: Optional[str] = None
    status: str = "CURRENT"
    parent_belief_ids: frozenset[str] = field(default_factory=frozenset)


class BeliefDAG:
    """In-memory DAG tracking both direct evidence-to-belief dependencies
    and derived belief-to-belief dependencies.

    Dependency tracking:
      1. Direct evidence: evidence_id -> set[belief_id]
      2. Derived beliefs: parent_belief_id -> set[derived_belief_id]

    Usage
    -----
      dag = BeliefDAG()
      dag.add_belief(belief)
      direct = dag.beliefs_depending_on("sample_inventoryservice:exists")
      derived = dag.derived_beliefs_for("component:sample_inventoryservice")
    """

    def __init__(self) -> None:
        # belief_id -> Belief
        self._beliefs: dict[str, Belief] = {}
        # evidence_id -> set of belief_ids that directly depend on it
        self._evidence_to_beliefs: dict[str, set[str]] = {}
        # parent_belief_id -> set of derived belief_ids
        self._belief_to_derived: dict[str, set[str]] = {}

    def add_belief(self, belief: Belief) -> None:
        """Register or replace a belief in the DAG.

        Ensures the dependency indexes (_evidence_to_beliefs and
        _belief_to_derived) are kept synchronized when a belief's
        evidence set or parent belief set changes.
        """
        old = self._beliefs.get(belief.belief_id)
        if old is not None:
            # Clean up obsolete evidence dependencies
            for eid in old.evidence_ids - belief.evidence_ids:
                s = self._evidence_to_beliefs.get(eid)
                if s:
                    s.discard(belief.belief_id)
                    if not s:
                        del self._evidence_to_beliefs[eid]
            # Clean up obsolete parent dependencies
            for pid in old.parent_belief_ids - belief.parent_belief_ids:
                s = self._belief_to_derived.get(pid)
                if s:
                    s.discard(belief.belief_id)
                    if not s:
                        del self._belief_to_derived[pid]

        self._beliefs[belief.belief_id] = belief

        for eid in belief.evidence_ids:
            self._evidence_to_beliefs.setdefault(eid, set()).add(belief.belief_id)
        for pid in belief.parent_belief_ids:
            self._belief_to_derived.setdefault(pid, set()).add(belief.belief_id)

    def remove_belief(self, belief_id: str) -> Optional[Belief]:
        """Remove a belief and clean up all its dependency index entries."""
        b = self._beliefs.pop(belief_id, None)
        if b is not None:
            for eid in b.evidence_ids:
                s = self._evidence_to_beliefs.get(eid)
                if s:
                    s.discard(belief_id)
                    if not s:
                        del self._evidence_to_beliefs[eid]
            for pid in b.parent_belief_ids:
                s = self._belief_to_derived.get(pid)
                if s:
                    s.discard(belief_id)
                    if not s:
                        del self._belief_to_derived[pid]
            # Also remove any registrations of this belief as a parent
            self._belief_to_derived.pop(belief_id, None)
        return b

    def get_belief(self, belief_id: str) -> Optional[Belief]:
        return self._beliefs.get(belief_id)

    def all_beliefs(self) -> list[Belief]:
        return list(self._beliefs.values())

    def beliefs_depending_on(self, evidence_id: str) -> list[Belief]:
        """Return all beliefs that directly depend on the given evidence_id."""
        belief_ids = self._evidence_to_beliefs.get(evidence_id, set())
        return [self._beliefs[bid] for bid in sorted(belief_ids) if bid in self._beliefs]

    def derived_beliefs_for(self, belief_id: str) -> list[Belief]:
        """Return beliefs that directly depend on the given parent belief_id."""
        derived_ids = self._belief_to_derived.get(belief_id, set())
        return [self._beliefs[bid] for bid in sorted(derived_ids) if bid in self._beliefs]

    def transitive_dependent_beliefs(self, seed_belief_ids: set[str]) -> list[Belief]:
        """Return all derived beliefs that transitively depend on seed_belief_ids,
        in topological traversal order (excluding the seeds themselves).
        """
        visited: set[str] = set()
        queue: deque[str] = deque(sorted(seed_belief_ids))
        result: list[Belief] = []

        while queue:
            current_id = queue.popleft()
            for child_id in sorted(self._belief_to_derived.get(current_id, set())):
                if child_id not in visited and child_id not in seed_belief_ids:
                    visited.add(child_id)
                    queue.append(child_id)
                    if child_id in self._beliefs:
                        result.append(self._beliefs[child_id])

        return result

    def mark_stale(self, belief_id: str) -> None:
        if belief_id in self._beliefs:
            self._beliefs[belief_id].status = "STALE"

    def mark_invalidated(self, belief_id: str) -> None:
        if belief_id in self._beliefs:
            self._beliefs[belief_id].status = "INVALIDATED"

    def stats(self) -> dict[str, int]:
        statuses = [b.status for b in self._beliefs.values()]
        return {
            "total": len(self._beliefs),
            "current": statuses.count("CURRENT"),
            "stale": statuses.count("STALE"),
            "invalidated": statuses.count("INVALIDATED"),
        }


class BitemporalLedger:
    """sqlite3-backed bitemporal belief ledger.

    Schema
    ------
    beliefs(
        belief_id          TEXT NOT NULL,
        description        TEXT NOT NULL,
        confidence         REAL NOT NULL,
        evidence_ids       TEXT NOT NULL, -- JSON array
        valid_from         TEXT NOT NULL,
        valid_to           TEXT,          -- NULL = open interval
        system_from        TEXT NOT NULL,
        system_to          TEXT,          -- NULL = current version
        status             TEXT NOT NULL,
        parent_belief_ids  TEXT DEFAULT '[]', -- JSON array
        PRIMARY KEY (belief_id, valid_from, system_from)
    )

    Partial unique index
    --------------------
    A partial unique index on (belief_id) WHERE system_to IS NULL guarantees
    that at any point in system-time, there is at most one active record
    for any logical belief_id. Overlapping current records are mathematically
    prevented.
    """

    _DDL = """
    CREATE TABLE IF NOT EXISTS beliefs (
        belief_id          TEXT NOT NULL,
        description        TEXT NOT NULL,
        confidence         REAL NOT NULL,
        evidence_ids       TEXT NOT NULL,
        valid_from         TEXT NOT NULL,
        valid_to           TEXT,
        system_from        TEXT NOT NULL,
        system_to          TEXT,
        status             TEXT NOT NULL,
        parent_belief_ids  TEXT DEFAULT '[]',
        PRIMARY KEY (belief_id, valid_from, system_from)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_belief_current
        ON beliefs(belief_id) WHERE system_to IS NULL;

    CREATE TABLE IF NOT EXISTS assertions (
        evidence_id   TEXT PRIMARY KEY,
        subject_id    TEXT NOT NULL,
        label         TEXT NOT NULL,
        source_file   TEXT NOT NULL,
        kind          TEXT NOT NULL,
        predicate     TEXT NOT NULL,
        object_id     TEXT NOT NULL DEFAULT '',
        object_label  TEXT NOT NULL DEFAULT ''
    );
    """

    def __init__(self, db_path: Path | str = ":memory:") -> None:
        self._db_path = str(db_path)
        self._con = sqlite3.connect(
            self._db_path, isolation_level=None, check_same_thread=False
        )
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON;")
        self._con.executescript(self._DDL)
        self._in_transaction: bool = False
        self._rollback_only: bool = False

    @contextlib.contextmanager
    def transaction(self):
        """Reentrant batch transaction context using explicit BEGIN IMMEDIATE.

        The outermost caller owns the transaction. Inner calls participate in the
        active transaction. If any inner operation fails, the transaction is marked
        rollback-only; even if the outer code catches the inner exception, any attempt
        to commit will abort with a rollback and raise RuntimeError.
        """
        if self._in_transaction:
            try:
                yield
            except Exception:
                self._rollback_only = True
                raise
            return

        self._in_transaction = True
        self._rollback_only = False
        self._con.execute("BEGIN IMMEDIATE")
        try:
            yield
            if self._rollback_only:
                self._con.execute("ROLLBACK")
                raise RuntimeError(
                    "Transaction marked as rollback-only due to inner failure; commit aborted."
                )
            self._con.execute("COMMIT")
        except Exception:
            try:
                self._con.execute("ROLLBACK")
            except sqlite3.OperationalError:
                pass
            raise
        finally:
            self._in_transaction = False
            self._rollback_only = False

    def save_assertions(self, assertions: list[Assertion]) -> None:
        """Persist or update active assertions in the ledger."""
        if not assertions:
            return
        with self.transaction():
            self._con.executemany(
                "INSERT INTO assertions (evidence_id, subject_id, label, source_file, kind, predicate, object_id, object_label) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(evidence_id) DO UPDATE SET "
                "subject_id=excluded.subject_id, label=excluded.label, source_file=excluded.source_file, "
                "kind=excluded.kind, predicate=excluded.predicate, object_id=excluded.object_id, object_label=excluded.object_label",
                [
                    (
                        a.evidence_id,
                        a.subject_id,
                        a.label,
                        a.source_file,
                        a.kind,
                        a.predicate,
                        a.object_id,
                        a.object_label,
                    )
                    for a in assertions
                ],
            )

    def delete_assertions(self, evidence_ids: set[str] | list[str]) -> None:
        """Remove retracted assertions from the active assertions store."""
        if not evidence_ids:
            return
        with self.transaction():
            self._con.executemany(
                "DELETE FROM assertions WHERE evidence_id = ?",
                [(eid,) for eid in evidence_ids],
            )

    def all_assertions(self) -> list[Assertion]:
        """Load all active assertions from the assertions table."""
        from ri.adapter import Assertion

        rows = self._con.execute(
            "SELECT evidence_id, subject_id, label, source_file, kind, predicate, object_id, object_label "
            "FROM assertions ORDER BY evidence_id"
        ).fetchall()
        return [
            Assertion(
                subject_id=row["subject_id"],
                label=row["label"],
                source_file=row["source_file"],
                kind=row["kind"],
                predicate=row["predicate"],
                object_id=row["object_id"] or "",
                object_label=row["object_label"] or "",
                evidence_id=row["evidence_id"],
            )
            for row in rows
        ]

    def upsert(self, belief: Belief, system_time: Optional[str] = None) -> None:
        """Insert a new belief record. Closes any existing open record
        for the same belief_id by setting its system_to to the transaction time.

        Strict timestamp ordering ensures the primary key
        (belief_id, valid_from, system_from) stays unique and system-time
        intervals remain non-zero and strictly monotonic.
        """
        now = system_time or belief.system_from or _utcnow()
        with self.transaction():
            # 1. Close existing open record for this belief_id.
            old_rows = self._con.execute(
                "SELECT system_from, valid_to FROM beliefs "
                "WHERE belief_id = ? AND system_to IS NULL",
                (belief.belief_id,),
            ).fetchall()

            close_time = now
            if old_rows:
                old_sf = old_rows[0]["system_from"]
                if old_sf >= close_time:
                    dt = datetime.fromisoformat(old_sf)
                    close_time = (dt + timedelta(microseconds=1)).isoformat()

                old_vt = old_rows[0]["valid_to"]
                new_old_vt = old_vt if old_vt is not None else belief.valid_from

                self._con.execute(
                    "UPDATE beliefs SET system_to = ?, valid_to = ? "
                    "WHERE belief_id = ? AND system_to IS NULL",
                    (close_time, new_old_vt, belief.belief_id),
                )

            # 2. Seamless interval continuity: new version starts exactly at close_time
            new_system_from = close_time if old_rows else now

            # 3. Insert the new version.
            self._con.execute(
                "INSERT INTO beliefs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    belief.belief_id,
                    belief.description,
                    belief.confidence,
                    _json.dumps(sorted(belief.evidence_ids)),
                    belief.valid_from,
                    belief.valid_to,
                    new_system_from,
                    belief.system_to,
                    belief.status,
                    _json.dumps(sorted(belief.parent_belief_ids)),
                ),
            )

    def retract(self, belief_id: str, valid_to: Optional[str] = None) -> None:
        """Retract a belief: closes the current system-time record and writes
        a new version marking it INVALIDATED with valid_to closed.
        """
        now = _utcnow()
        with self.transaction():
            current = self._con.execute(
                "SELECT * FROM beliefs WHERE belief_id = ? AND system_to IS NULL",
                (belief_id,),
            ).fetchone()
            if not current:
                return

            v_to = valid_to or now
            close_time = now
            cur_sf = current["system_from"]
            if cur_sf >= close_time:
                dt = datetime.fromisoformat(cur_sf)
                close_time = (dt + timedelta(microseconds=1)).isoformat()

            self._con.execute(
                "UPDATE beliefs SET system_to = ? WHERE belief_id = ? AND system_to IS NULL",
                (close_time, belief_id),
            )

            new_system_from = close_time

            self._con.execute(
                "INSERT INTO beliefs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    current["belief_id"],
                    f"{current['description']} [RETRACTED]",
                    0.0,
                    current["evidence_ids"],
                    current["valid_from"],
                    v_to,
                    new_system_from,
                    None,
                    "INVALIDATED",
                    current["parent_belief_ids"],
                ),
            )

    def current_beliefs(self) -> list[sqlite3.Row]:
        """Return all open (current system-time) belief records."""
        return self._con.execute(
            "SELECT * FROM beliefs WHERE system_to IS NULL ORDER BY belief_id"
        ).fetchall()

    def as_of_system_time(self, system_time: str) -> list[sqlite3.Row]:
        """Query beliefs as recorded by the system at system_time."""
        return self._con.execute(
            "SELECT * FROM beliefs "
            "WHERE system_from <= ? AND (system_to IS NULL OR system_to > ?) "
            "ORDER BY belief_id",
            (system_time, system_time),
        ).fetchall()

    def as_of_valid_time(
        self, valid_time: str, system_time: Optional[str] = None
    ) -> list[sqlite3.Row]:
        """Query beliefs that held in the domain at valid_time.

        If system_time is specified, performs a full bitemporal point query
        evaluating validity as known to the system at that historical time.
        """
        if system_time is None:
            return self._con.execute(
                "SELECT * FROM beliefs "
                "WHERE system_to IS NULL "
                "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
                "ORDER BY belief_id",
                (valid_time, valid_time),
            ).fetchall()

        return self._con.execute(
            "SELECT * FROM beliefs "
            "WHERE system_from <= ? AND (system_to IS NULL OR system_to > ?) "
            "AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
            "ORDER BY belief_id",
            (system_time, system_time, valid_time, valid_time),
        ).fetchall()

    def history(self, belief_id: str) -> list[sqlite3.Row]:
        """Return full history for a belief_id, oldest first."""
        return self._con.execute(
            "SELECT * FROM beliefs WHERE belief_id = ? ORDER BY system_from",
            (belief_id,),
        ).fetchall()

    def close(self) -> None:
        self._con.close()


# Backward compatibility alias for prior spelling
BitemoralLedger = BitemporalLedger

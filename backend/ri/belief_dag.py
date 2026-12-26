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
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from ri.adapter import Assertion


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_time(value: str) -> str:
    """Normalize a timezone-aware observation or validity bound to UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("A timezone-aware ISO-8601 timestamp is required")
    return parsed.astimezone(timezone.utc).isoformat()


def validity_interval(start: Optional[str], end: Optional[str]) -> tuple[str, Optional[str]]:
    """Empty start denotes unknown validity. Known intervals are [start, end)."""
    lower = normalize_time(start) if start else ""
    upper = normalize_time(end) if end is not None else None
    if lower and upper is not None and lower >= upper:
        raise ValueError("valid_to must be after valid_from")
    return lower, upper


def retraction_interval(belief: Belief, cutoff: str | None) -> tuple[str, str | None]:
    """Keep the cutoff while omitting an inapplicable start from the retracted version."""
    if cutoff is None:
        return belief.valid_from, belief.valid_to
    end = normalize_time(cutoff)
    if belief.valid_to is not None:
        end = min(end, belief.valid_to)
    start = belief.valid_from if belief.valid_from < end else ""
    return start, end


def _topological_order(parents: dict[str, frozenset[str]]) -> list[str]:
    try:
        return list(TopologicalSorter({
            key: sorted(value) for key, value in sorted(parents.items())
        }).static_order())
    except CycleError as exc:
        raise ValueError(f"Dependency cycle: {exc.args[1]}") from exc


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
    valid_from        : inclusive UTC domain start, or empty when unknown
    valid_to          : exclusive UTC domain end, None when no end is known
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


    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Belief:
        return cls(
            belief_id=row["belief_id"], description=row["description"],
            confidence=row["confidence"], evidence_ids=frozenset(_json.loads(row["evidence_ids"])),
            valid_from=row["valid_from"], valid_to=row["valid_to"],
            system_from=row["system_from"], system_to=row["system_to"], status=row["status"],
            parent_belief_ids=frozenset(_json.loads(row["parent_belief_ids"] or "[]")),
        )


class CorpusBindingError(RuntimeError):
    """An operation does not match the ledger's corpus identity."""


class IncompatibleLedgerError(CorpusBindingError):
    """A historical ledger or extraction contract cannot be used here."""


@dataclass(frozen=True)
class LedgerBinding:
    """Explicit corpus, extraction-contract, and snapshot-lineage identity binding."""

    corpus_id: str
    corpus_root: str
    extractor_provider: str
    extractor_version: str
    contract_version: str
    extraction_config: dict[str, Any]
    bootstrap_snapshot_hash: str
    last_snapshot_hash: str
    snapshot_sequence: int = 1
    bound_at: str = ""
    updated_at: str = ""

    def identity_tuple(self) -> tuple[Any, ...]:
        """Fields defining immutable corpus + extraction contract compatibility."""
        return (
            self.corpus_id,
            self.corpus_root,
            self.extractor_provider,
            self.extractor_version,
            self.contract_version,
            _json.dumps(self.extraction_config, sort_keys=True, separators=(",", ":")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "corpus_id": self.corpus_id,
            "corpus_root": self.corpus_root,
            "extractor_provider": self.extractor_provider,
            "extractor_version": self.extractor_version,
            "contract_version": self.contract_version,
            "extraction_config": dict(self.extraction_config),
            "bootstrap_snapshot_hash": self.bootstrap_snapshot_hash,
            "last_snapshot_hash": self.last_snapshot_hash,
            "snapshot_sequence": self.snapshot_sequence,
            "bound_at": self.bound_at,
            "updated_at": self.updated_at,
        }


@dataclass
class _DAGIndexes:
    beliefs: dict[str, Belief] = field(default_factory=dict)
    evidence: dict[str, set[str]] = field(default_factory=dict)
    derived: dict[str, set[str]] = field(default_factory=dict)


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
        self._indexes = _DAGIndexes()

    @property
    def _beliefs(self) -> dict[str, Belief]:
        return self._indexes.beliefs

    @property
    def _evidence_to_beliefs(self) -> dict[str, set[str]]:
        return self._indexes.evidence

    @property
    def _belief_to_derived(self) -> dict[str, set[str]]:
        return self._indexes.derived

    def add_belief(self, belief: Belief) -> None:
        """Register or replace a belief in the DAG.

        Ensures the dependency indexes (_evidence_to_beliefs and
        _belief_to_derived) are kept synchronized when a belief's
        evidence set or parent belief set changes.
        """
        if belief.parent_belief_ids:
            self.validate_updates([belief])
        self._register_belief(belief)

    def validate_updates(self, beliefs: list[Belief]) -> None:
        parents = {key: value.parent_belief_ids for key, value in self._beliefs.items()}
        parents.update((belief.belief_id, belief.parent_belief_ids) for belief in beliefs)
        _topological_order(parents)

    def add_beliefs(self, beliefs: list[Belief]) -> None:
        """Apply a batch only after validating its final dependency graph."""
        self.validate_updates(beliefs)
        for belief in beliefs:
            self._register_belief(belief)

    def replace_all(self, beliefs: list[Belief]) -> None:
        """Build replacement indexes before publishing a restored state."""
        restored = BeliefDAG()
        restored.add_beliefs(beliefs)
        self._adopt(restored)

    def stage_updates(self, beliefs: list[Belief]) -> BeliefDAG:
        """Prepare independent indexes for publication after a successful commit."""
        next_by_id = {**self._beliefs, **{belief.belief_id: belief for belief in beliefs}}
        staged = BeliefDAG()
        staged.add_beliefs(list(next_by_id.values()))
        return staged

    def _adopt(self, staged: BeliefDAG) -> None:
        self._indexes = staged._indexes

    def _register_belief(self, belief: Belief) -> None:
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

        self._beliefs[belief.belief_id] = replace(
            belief, evidence_ids=frozenset(belief.evidence_ids),
            parent_belief_ids=frozenset(belief.parent_belief_ids),
        )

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
        return b

    def get_belief(self, belief_id: str) -> Optional[Belief]:
        belief = self._beliefs.get(belief_id)
        return replace(belief) if belief is not None else None

    def all_beliefs(self) -> list[Belief]:
        return [replace(belief) for belief in self._beliefs.values()]

    def beliefs_depending_on(self, evidence_id: str) -> list[Belief]:
        """Return all beliefs that directly depend on the given evidence_id."""
        indexes = self._indexes
        return [replace(indexes.beliefs[bid]) for bid in sorted(indexes.evidence.get(evidence_id, ()))
                if bid in indexes.beliefs]

    def derived_beliefs_for(self, belief_id: str) -> list[Belief]:
        """Return beliefs that directly depend on the given parent belief_id."""
        indexes = self._indexes
        return [replace(indexes.beliefs[bid]) for bid in sorted(indexes.derived.get(belief_id, ()))
                if bid in indexes.beliefs]

    def transitive_dependent_beliefs(self, seed_belief_ids: set[str]) -> list[Belief]:
        """Return all derived beliefs that transitively depend on seed_belief_ids,
        in topological traversal order (excluding the seeds themselves).
        """
        indexes = self._indexes
        visited: set[str] = set()
        queue: deque[str] = deque(sorted(seed_belief_ids))
        while queue:
            current_id = queue.popleft()
            for child_id in sorted(indexes.derived.get(current_id, set())):
                if child_id not in visited and child_id not in seed_belief_ids:
                    visited.add(child_id)
                    queue.append(child_id)
        descendants = visited & indexes.beliefs.keys()
        parents = {bid: indexes.beliefs[bid].parent_belief_ids & descendants for bid in descendants}
        return [replace(indexes.beliefs[bid]) for bid in _topological_order(parents)]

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
        evidence_id           TEXT PRIMARY KEY,
        subject_id            TEXT NOT NULL,
        label                 TEXT NOT NULL,
        source_file           TEXT NOT NULL,
        kind                  TEXT NOT NULL,
        predicate             TEXT NOT NULL,
        object_id             TEXT NOT NULL DEFAULT '',
        object_label          TEXT NOT NULL DEFAULT '',
        subject_kind          TEXT NOT NULL DEFAULT '',
        object_kind           TEXT NOT NULL DEFAULT '',
        source_locations      TEXT NOT NULL DEFAULT '[]',
        confidence_tier       TEXT NOT NULL DEFAULT 'UNSPECIFIED',
        upstream_origin       TEXT NOT NULL DEFAULT 'unknown',
        context               TEXT NOT NULL DEFAULT '',
        support_records       TEXT NOT NULL DEFAULT '[]',
        confidence_calibrated INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS ledger_binding (
        binding_key             TEXT PRIMARY KEY CHECK (binding_key = 'active'),
        corpus_id               TEXT NOT NULL,
        corpus_root             TEXT NOT NULL,
        extractor_provider      TEXT NOT NULL,
        extractor_version       TEXT NOT NULL,
        contract_version        TEXT NOT NULL,
        extraction_config       TEXT NOT NULL,
        bootstrap_snapshot_hash TEXT NOT NULL,
        last_snapshot_hash      TEXT NOT NULL,
        snapshot_sequence       INTEGER NOT NULL DEFAULT 1,
        bound_at                TEXT NOT NULL,
        updated_at              TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS ri_engine_state (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        initialized_at TEXT NOT NULL
    );
    """

    _DERIVED_DDL = """
    CREATE TABLE IF NOT EXISTS derived_beliefs (
        belief_id        TEXT PRIMARY KEY,
        rule_id          TEXT NOT NULL,
        params           TEXT NOT NULL,
        evidence_ids     TEXT NOT NULL,
        parent_belief_ids TEXT NOT NULL,
        research_state   TEXT NOT NULL,
        storage_status   TEXT NOT NULL,
        confidence       REAL NOT NULL,
        explanation      TEXT NOT NULL,
        conflict_flag    INTEGER NOT NULL DEFAULT 0,
        active_supports  TEXT NOT NULL DEFAULT '[]',
        version          INTEGER NOT NULL DEFAULT 1,
        updated_at       TEXT NOT NULL
    );
    """

    _DERIVED_PENDING_DDL = """
    CREATE TABLE IF NOT EXISTS derived_pending (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        marked_at TEXT NOT NULL,
        valid_from TEXT,
        valid_to TEXT
    );
    """

    def __init__(self, db_path: Path | str = ":memory:") -> None:
        self._lock = RLock()
        self._db_path = str(db_path)
        self._con = sqlite3.connect(
            self._db_path, isolation_level=None, check_same_thread=False
        )
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON;")
        self._in_transaction: bool = False
        self._rollback_only: bool = False
        self._legacy_unbound_historical: bool = False

        existing_tables = {
            row["name"]
            for row in self._con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        required = {"beliefs", "assertions", "ledger_binding", "ri_engine_state"}
        if existing_tables and not required.issubset(existing_tables):
            self._legacy_unbound_historical = True
        if not self._legacy_unbound_historical and "assertions" in existing_tables:
            columns = {row["name"] for row in self._con.execute("PRAGMA table_info(assertions)")}
            self._legacy_unbound_historical = not {
                "evidence_id", "subject_id", "label", "source_file", "kind", "predicate",
                "object_id", "object_label", "subject_kind", "object_kind", "source_locations",
                "confidence_tier", "upstream_origin", "context", "support_records", "confidence_calibrated",
            }.issubset(columns)
        if not self._legacy_unbound_historical and "derived_pending" in existing_tables:
            pending_columns = {row["name"] for row in self._con.execute("PRAGMA table_info(derived_pending)")}
            if not {"valid_from", "valid_to"}.issubset(pending_columns):
                self.close()
                raise IncompatibleLedgerError("Derived recovery schema is incompatible. Use a fresh product ledger.")
        if not existing_tables:
            try:
                self._con.executescript("BEGIN IMMEDIATE; " + self._DDL + "COMMIT;")
            except BaseException:
                self._con.close()
                raise
        if not self._legacy_unbound_historical:
            # Additive derived-belief state tables; safe on pre-existing
            # canonical DBs.
            self._con.execute(self._DERIVED_DDL)
            self._con.execute(self._DERIVED_PENDING_DDL)

    _known_valid_start = "valid_from <> ''"

    @property
    def _connection_in_transaction(self) -> bool:
        return self._con.in_transaction

    def _begin_transaction(self) -> None:
        self._execute("BEGIN IMMEDIATE")

    def _execute(self, statement: str, params=()):
        return self._con.execute(statement, params)

    def _execute_many(self, statement: str, values):
        self._con.executemany(statement, values)

    def _table_exists(self, name: str) -> bool:
        return self._execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,),
        ).fetchone() is not None

    @staticmethod
    def _encode_json(value, **options):
        return _json.dumps(value, **options)

    @staticmethod
    def _stored_valid_start(start: str) -> str | None:
        return start

    def is_legacy_unbound_historical(self) -> bool:
        """True if opened against an older historical ledger lacking binding/provenance schema."""
        return self._legacy_unbound_historical

    def _require_writable_canonical_schema(self) -> None:
        if self._legacy_unbound_historical:
            raise IncompatibleLedgerError(
                "Existing historical ledger was created under an incompatible pre-canonical "
                "schema without corpus/contract binding. Reconstruct a fresh ledger instead of "
                "mutating historical records in-place."
            )

    @contextlib.contextmanager
    def state_operation(self):
        """Serialize an engine operation through staging, commit and memory sync."""
        with self._lock:
            self._require_writable_canonical_schema()
            if self._connection_in_transaction or self._in_transaction:
                raise RuntimeError("Engine operation requires ownership of its transaction")
            yield

    @contextlib.contextmanager
    def transaction(self):
        """Own one database transaction. Same-thread nested ledger calls share it."""
        with self._lock:
            self._require_writable_canonical_schema()
            if self._in_transaction:
                try:
                    yield
                except BaseException:
                    self._rollback_only = True
                    raise
                return
            if self._connection_in_transaction:
                raise RuntimeError("Caller-owned raw database transactions are unsupported")
            # A locked database must leave ownership flags untouched.
            self._begin_transaction()
            self._in_transaction = True
            self._rollback_only = False
            try:
                yield
                if self._rollback_only:
                    raise RuntimeError(
                        "Transaction marked as rollback-only due to inner failure; commit aborted."
                    )
                self._execute("COMMIT")
            except BaseException:
                if self._connection_in_transaction:
                    self._execute("ROLLBACK")
                raise
            finally:
                self._in_transaction = False
                self._rollback_only = False

    def mark_initialized(self, system_time: str) -> None:
        with self.transaction():
            self._execute(
                "INSERT INTO ri_engine_state VALUES (1, ?) ON CONFLICT(singleton) DO NOTHING",
                (normalize_time(system_time),),
            )

    def initialized(self) -> bool:
        with self._lock:
            return self._execute("SELECT 1 FROM ri_engine_state WHERE singleton = 1").fetchone() is not None

    def last_recorded_time(self) -> Optional[str]:
        with self._lock:
            row = self._execute(
                "SELECT MAX(stamp) AS latest FROM (SELECT MAX(system_from) AS stamp FROM beliefs "
                "UNION ALL SELECT initialized_at FROM ri_engine_state) AS stamps"
            ).fetchone()
            return row["latest"]

    def get_binding(self) -> Optional[LedgerBinding]:
        with self._lock:
            if self._legacy_unbound_historical:
                return None
            row = self._execute(
                "SELECT * FROM ledger_binding WHERE binding_key = 'active'"
            ).fetchone()
            if not row:
                return None
            return LedgerBinding(
                corpus_id=row["corpus_id"],
                corpus_root=row["corpus_root"],
                extractor_provider=row["extractor_provider"],
                extractor_version=row["extractor_version"],
                contract_version=row["contract_version"],
                extraction_config=_json.loads(row["extraction_config"]),
                bootstrap_snapshot_hash=row["bootstrap_snapshot_hash"],
                last_snapshot_hash=row["last_snapshot_hash"],
                snapshot_sequence=int(row["snapshot_sequence"]),
                bound_at=row["bound_at"],
                updated_at=row["updated_at"],
            )

    def set_binding(self, binding: LedgerBinding) -> LedgerBinding:
        self._require_writable_canonical_schema()
        now = _utcnow()
        stored = LedgerBinding(
            corpus_id=binding.corpus_id,
            corpus_root=binding.corpus_root,
            extractor_provider=binding.extractor_provider,
            extractor_version=binding.extractor_version,
            contract_version=binding.contract_version,
            extraction_config=dict(binding.extraction_config),
            bootstrap_snapshot_hash=binding.bootstrap_snapshot_hash,
            last_snapshot_hash=binding.last_snapshot_hash,
            snapshot_sequence=binding.snapshot_sequence,
            bound_at=binding.bound_at or now,
            updated_at=binding.updated_at or now,
        )
        with self.transaction():
            existing = self.get_binding()
            if existing is not None and existing.identity_tuple() != stored.identity_tuple():
                raise CorpusBindingError(
                    f"Ledger is already bound to corpus '{existing.corpus_root}' "
                    f"({existing.extractor_provider}=={existing.extractor_version}, "
                    f"contract={existing.contract_version}); refusing binding to "
                    f"'{stored.corpus_root}' ({stored.extractor_provider}=={stored.extractor_version}, "
                    f"contract={stored.contract_version})."
                )
            self._execute(
                "INSERT INTO ledger_binding ("
                "binding_key, corpus_id, corpus_root, extractor_provider, extractor_version, "
                "contract_version, extraction_config, bootstrap_snapshot_hash, last_snapshot_hash, "
                "snapshot_sequence, bound_at, updated_at"
                ") VALUES ('active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(binding_key) DO UPDATE SET "
                "last_snapshot_hash=excluded.last_snapshot_hash, "
                "snapshot_sequence=excluded.snapshot_sequence, "
                "updated_at=excluded.updated_at",
                (
                    stored.corpus_id,
                    stored.corpus_root,
                    stored.extractor_provider,
                    stored.extractor_version,
                    stored.contract_version,
                    self._encode_json(stored.extraction_config, sort_keys=True, separators=(",", ":")),
                    stored.bootstrap_snapshot_hash,
                    stored.last_snapshot_hash,
                    stored.snapshot_sequence,
                    stored.bound_at,
                    stored.updated_at,
                ),
            )
        return stored

    def update_snapshot_lineage(self, last_snapshot_hash: str) -> LedgerBinding:
        self._require_writable_canonical_schema()
        with self.transaction():
            existing = self.get_binding()
            if existing is None:
                raise CorpusBindingError("Cannot update snapshot lineage on an unbound ledger.")
            updated = LedgerBinding(
                corpus_id=existing.corpus_id,
                corpus_root=existing.corpus_root,
                extractor_provider=existing.extractor_provider,
                extractor_version=existing.extractor_version,
                contract_version=existing.contract_version,
                extraction_config=existing.extraction_config,
                bootstrap_snapshot_hash=existing.bootstrap_snapshot_hash,
                last_snapshot_hash=last_snapshot_hash,
                snapshot_sequence=existing.snapshot_sequence + 1,
                bound_at=existing.bound_at,
                updated_at=_utcnow(),
            )
            self.set_binding(updated)
            return updated

    def save_assertions(self, assertions: list[Assertion]) -> None:
        self._require_writable_canonical_schema()
        if not assertions:
            return
        with self.transaction():
            self._execute_many(
                "INSERT INTO assertions ("
                "evidence_id, subject_id, label, source_file, kind, predicate, "
                "object_id, object_label, subject_kind, object_kind, source_locations, "
                "confidence_tier, upstream_origin, context, support_records, confidence_calibrated"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(evidence_id) DO UPDATE SET "
                "subject_id=excluded.subject_id, label=excluded.label, source_file=excluded.source_file, "
                "kind=excluded.kind, predicate=excluded.predicate, object_id=excluded.object_id, "
                "object_label=excluded.object_label, subject_kind=excluded.subject_kind, "
                "object_kind=excluded.object_kind, source_locations=excluded.source_locations, "
                "confidence_tier=excluded.confidence_tier, upstream_origin=excluded.upstream_origin, "
                "context=excluded.context, support_records=excluded.support_records, "
                "confidence_calibrated=excluded.confidence_calibrated",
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
                        a.subject_kind,
                        a.object_kind,
                        self._encode_json(list(a.source_locations)),
                        a.confidence_tier,
                        a.upstream_origin,
                        a.context,
                        self._encode_json(list(a.support_records), sort_keys=True),
                        a.confidence_calibrated,
                    )
                    for a in assertions
                ],
            )

    def delete_assertions(self, evidence_ids: set[str] | list[str]) -> None:
        self._require_writable_canonical_schema()
        if not evidence_ids:
            return
        with self.transaction():
            self._execute_many(
                "DELETE FROM assertions WHERE evidence_id = ?",
                [(eid,) for eid in evidence_ids],
            )

    def all_assertions(self) -> list[Assertion]:
        with self._lock:
            from ri.adapter import Assertion

            if self._legacy_unbound_historical:
                rows = self._execute(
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

            rows = self._execute(
                "SELECT evidence_id, subject_id, label, source_file, kind, predicate, "
                "object_id, object_label, subject_kind, object_kind, source_locations, "
                "confidence_tier, upstream_origin, context, support_records, confidence_calibrated "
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
                    subject_kind=row["subject_kind"] or "",
                    object_kind=row["object_kind"] or "",
                    source_locations=tuple(_json.loads(row["source_locations"] or "[]")),
                    confidence_tier=row["confidence_tier"] or "UNSPECIFIED",
                    upstream_origin=row["upstream_origin"] or "unknown",
                    context=row["context"] or "",
                    support_records=tuple(_json.loads(row["support_records"] or "[]")),
                    confidence_calibrated=bool(row["confidence_calibrated"]),
                )
                for row in rows
            ]

    def upsert(self, belief: Belief, system_time: Optional[str] = None) -> None:
        """Close only the old system interval, then record the new valid window."""
        with self.transaction():
            now = normalize_time(system_time or belief.system_from or _utcnow())
            start, end = validity_interval(belief.valid_from, belief.valid_to)
            system_to = normalize_time(belief.system_to) if belief.system_to is not None else None
            if belief.parent_belief_ids:
                parents = {
                    row["belief_id"]: frozenset(_json.loads(row["parent_belief_ids"] or "[]"))
                    for row in self.current_beliefs()
                }
                parents[belief.belief_id] = belief.parent_belief_ids
                _topological_order(parents)
            old = self._execute(
                "SELECT system_from FROM beliefs WHERE belief_id = ? AND system_to IS NULL",
                (belief.belief_id,),
            ).fetchone()
            if old is not None and normalize_time(old["system_from"]) >= now:
                now = (datetime.fromisoformat(normalize_time(old["system_from"])) + timedelta(microseconds=1)).isoformat()
            if system_to is not None and system_to <= now:
                raise ValueError("system_to must be after system_from")
            if old is not None:
                self._execute(
                    "UPDATE beliefs SET system_to = ? WHERE belief_id = ? AND system_to IS NULL",
                    (now, belief.belief_id),
                )
            self._execute(
                "INSERT INTO beliefs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (belief.belief_id, belief.description, belief.confidence,
                 self._encode_json(sorted(belief.evidence_ids)), self._stored_valid_start(start), end, now, system_to,
                 belief.status, self._encode_json(sorted(belief.parent_belief_ids))),
            )

    def retract(self, belief_id: str, valid_to: Optional[str] = None) -> None:
        """Record a retraction without retroactively changing prior knowledge."""
        with self.transaction():
            row = self._execute(
                "SELECT * FROM beliefs WHERE belief_id = ? AND system_to IS NULL", (belief_id,)
            ).fetchone()
            if row is not None:
                belief = Belief.from_row(row)
                belief.valid_from, belief.valid_to = retraction_interval(belief, valid_to)
                belief.status = "INVALIDATED"
                belief.confidence = 0.0
                belief.description += " [RETRACTED]"
                self.upsert(belief, system_time=_utcnow())

    def current_beliefs(self) -> list[sqlite3.Row]:
        """Return all open (current system-time) belief records."""
        with self._lock:
            return self._execute(
                "SELECT * FROM beliefs WHERE system_to IS NULL ORDER BY belief_id"
            ).fetchall()

    def as_of_system_time(self, system_time: str) -> list[sqlite3.Row]:
        """Query beliefs as recorded by the system at system_time."""
        with self._lock:
            return self._execute(
                "SELECT * FROM beliefs "
                "WHERE system_from <= ? AND (system_to IS NULL OR system_to > ?) "
                "ORDER BY belief_id",
                (normalize_time(system_time), normalize_time(system_time)),
            ).fetchall()

    def as_of_valid_time(
        self, valid_time: str, system_time: Optional[str] = None
    ) -> list[sqlite3.Row]:
        """Query beliefs that held in the domain at valid_time.

        If system_time is specified, performs a full bitemporal point query
        evaluating validity as known to the system at that historical time.
        """
        with self._lock:
            valid_time = normalize_time(valid_time)
            if system_time is None:
                return self._execute(
                    "SELECT * FROM beliefs "
                    "WHERE system_to IS NULL "
                    f"AND {self._known_valid_start} AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
                    "ORDER BY belief_id",
                    (valid_time, valid_time),
                ).fetchall()

            return self._execute(
                "SELECT * FROM beliefs "
                "WHERE system_from <= ? AND (system_to IS NULL OR system_to > ?) "
                f"AND {self._known_valid_start} AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?) "
                "ORDER BY belief_id",
                (normalize_time(system_time), normalize_time(system_time), valid_time, valid_time),
            ).fetchall()

    def belief_accounting(self) -> dict:
        """Count persisted assertion, logical belief and revision populations without conflating them."""
        with self.transaction():
            assertions = self._execute("SELECT COUNT(*) AS n FROM assertions").fetchone()["n"]
            populations = self._execute(
                "SELECT CASE WHEN d.belief_id IS NULL THEN 'base' ELSE 'derived' END AS kind, "
                "b.status, COUNT(*) AS n FROM beliefs b "
                "LEFT JOIN derived_beliefs d ON d.belief_id=b.belief_id "
                "WHERE b.system_to IS NULL GROUP BY 1, b.status"
            ).fetchall()
            prior = self._execute("SELECT COUNT(*) AS n FROM beliefs WHERE system_to IS NOT NULL").fetchone()["n"]
            derived = self._execute(
                "SELECT research_state, COUNT(*) AS n FROM derived_beliefs GROUP BY research_state"
            ).fetchall()
        base_by_status = {r["status"]: r["n"] for r in populations if r["kind"] == "base"}
        derived_by_status = {r["status"]: r["n"] for r in populations if r["kind"] == "derived"}
        outcomes = {r["research_state"]: r["n"] for r in derived}
        base_count = sum(base_by_status.values())
        derived_count = sum(derived_by_status.values())
        return {
            "assertions": assertions,
            "latest_base_beliefs": base_count,
            "latest_derived_beliefs": derived_count,
            "latest_system_beliefs": base_count + derived_count,
            "latest_base_by_status": base_by_status,
            "latest_derived_by_status": derived_by_status,
            "prior_system_revisions": prior,
            "materialized_rule_outcomes": sum(outcomes.values()),
            "derived_outcomes": outcomes,
        }

    def save_derived_state(self, record: dict) -> None:
        """Upsert one derived-belief evaluation record inside the caller's transaction."""
        self._execute(
            "INSERT INTO derived_beliefs ("
            "belief_id, rule_id, params, evidence_ids, parent_belief_ids, research_state, "
            "storage_status, confidence, explanation, conflict_flag, active_supports, version, updated_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(belief_id) DO UPDATE SET "
            "rule_id=excluded.rule_id, params=excluded.params, evidence_ids=excluded.evidence_ids, "
            "parent_belief_ids=excluded.parent_belief_ids, research_state=excluded.research_state, "
            "storage_status=excluded.storage_status, confidence=excluded.confidence, "
            "explanation=excluded.explanation, conflict_flag=excluded.conflict_flag, "
            "active_supports=excluded.active_supports, version=excluded.version, updated_at=excluded.updated_at",
            (
                record["belief_id"], record["rule_id"], self._encode_json(record["params"], sort_keys=True),
                self._encode_json(sorted(record["evidence_ids"])), self._encode_json(sorted(record["parent_belief_ids"])),
                record["research_state"], record["storage_status"], record["confidence"],
                record["explanation"], record["conflict_flag"],
                self._encode_json(sorted(record["active_supports"])), record["version"], record["updated_at"],
            ),
        )

    def load_derived_states(self) -> list[dict]:
        """Return all persisted derived-belief evaluation records."""
        with self._lock:
            if not self._table_exists("derived_beliefs"):
                return []
            rows = self._execute(
                "SELECT * FROM derived_beliefs ORDER BY belief_id"
            ).fetchall()
        return [
            {
                "belief_id": row["belief_id"],
                "rule_id": row["rule_id"],
                "params": _json.loads(row["params"]),
                "evidence_ids": frozenset(_json.loads(row["evidence_ids"])),
                "parent_belief_ids": frozenset(_json.loads(row["parent_belief_ids"])),
                "research_state": row["research_state"],
                "storage_status": row["storage_status"],
                "confidence": row["confidence"],
                "explanation": row["explanation"],
                "conflict_flag": bool(row["conflict_flag"]),
                "active_supports": frozenset(_json.loads(row["active_supports"])),
                "version": row["version"],
            }
            for row in rows
        ]

    def mark_derived_pending(
        self, system_time: Optional[str] = None,
        valid_from: Optional[str] = None, valid_to: Optional[str] = None,
    ) -> None:
        """Durably flag that committed evidence lacks derived revalidation.

        Designed to run inside the base commit transaction so the marker is
        atomic with the evidence update it qualifies.
        """
        with self.transaction():
            self._execute(
                "INSERT INTO derived_pending (singleton, marked_at, valid_from, valid_to) VALUES (1, ?, ?, ?) "
                "ON CONFLICT(singleton) DO UPDATE SET marked_at=excluded.marked_at, "
                "valid_from=excluded.valid_from, valid_to=excluded.valid_to",
                (normalize_time(system_time or _utcnow()), valid_from or None, valid_to),
            )

    def derived_pending_interval(self) -> tuple[str, Optional[str]]:
        with self._lock:
            row = self._execute(
                "SELECT valid_from, valid_to FROM derived_pending WHERE singleton = 1",
            ).fetchone()
            return (row["valid_from"] or "", row["valid_to"]) if row else ("", None)

    def clear_derived_pending(self) -> None:
        """Clear the pending marker inside the derived persist transaction."""
        with self.transaction():
            self._execute("DELETE FROM derived_pending WHERE singleton = 1")

    def is_derived_pending(self) -> bool:
        """True while committed evidence awaits derived-belief revalidation."""
        with self._lock:
            if not self._table_exists("derived_pending"):
                return False
            return self._execute(
                "SELECT 1 FROM derived_pending WHERE singleton = 1"
            ).fetchone() is not None

    def history(self, belief_id: str) -> list[sqlite3.Row]:
        """Return full history for a belief_id, oldest first."""
        with self._lock:
            return self._execute(
                "SELECT * FROM beliefs WHERE belief_id = ? ORDER BY system_from",
                (belief_id,),
            ).fetchall()

    def close(self) -> None:
        with self._lock:
            self._con.close()



# Backward compatibility alias for prior spelling
BitemoralLedger = BitemporalLedger

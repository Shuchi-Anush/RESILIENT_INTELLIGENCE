from __future__ import annotations

import json
from datetime import datetime, timezone
from threading import RLock

from ri.belief_dag import BitemporalLedger, IncompatibleLedgerError


# Derive the backend DDL from the reference schema so column order and defaults
# remain aligned with the shared ledger statements.
def _postgres_schema() -> str:
    schema = BitemporalLedger._DDL + BitemporalLedger._DERIVED_DDL + BitemporalLedger._DERIVED_PENDING_DDL
    columns = {
        "valid_from": "TIMESTAMPTZ",
        "valid_to": "TIMESTAMPTZ",
        "system_from": "TIMESTAMPTZ NOT NULL",
        "system_to": "TIMESTAMPTZ",
        "bound_at": "TIMESTAMPTZ NOT NULL",
        "updated_at": "TIMESTAMPTZ NOT NULL",
        "initialized_at": "TIMESTAMPTZ NOT NULL",
        "marked_at": "TIMESTAMPTZ NOT NULL",
        "evidence_ids": "JSONB NOT NULL",
        "parent_belief_ids": "JSONB NOT NULL DEFAULT '[]'::jsonb",
        "source_locations": "JSONB NOT NULL DEFAULT '[]'::jsonb",
        "support_records": "JSONB NOT NULL DEFAULT '[]'::jsonb",
        "active_supports": "JSONB NOT NULL DEFAULT '[]'::jsonb",
        "params": "JSONB NOT NULL",
        "extraction_config": "JSONB NOT NULL",
        "confidence": "DOUBLE PRECISION NOT NULL",
        "confidence_calibrated": "BOOLEAN NOT NULL DEFAULT FALSE",
        "conflict_flag": "BOOLEAN NOT NULL DEFAULT FALSE",
        "snapshot_sequence": "BIGINT NOT NULL DEFAULT 1",
        "version": "BIGINT NOT NULL DEFAULT 1",
        "singleton": "SMALLINT PRIMARY KEY CHECK (singleton = 1)",
    }
    lines = []
    for line in schema.splitlines():
        name = line.strip().split(" ", 1)[0]
        if name in columns:
            suffix = "," if line.rstrip().endswith(",") else ""
            line = f"    {name} {columns[name]}{suffix}"
        lines.append(line)
    return "\n".join(lines).replace(
        "PRIMARY KEY (belief_id, valid_from, system_from)",
        "PRIMARY KEY (belief_id, system_from),\n"
        "    CHECK (valid_from IS NULL OR valid_to IS NULL OR valid_to > valid_from),\n"
        "    CHECK (system_to IS NULL OR system_to > system_from)",
    )


def _ledger_rows(cursor):
    columns = cursor.description
    names = [column.name for column in columns] if columns else []
    json_indexes = {i for i, column in enumerate(columns or ()) if column.type_code == 3802}

    def convert(values):
        result = {}
        for i, (name, value) in enumerate(zip(names, values)):
            if isinstance(value, datetime):
                value = value.astimezone(timezone.utc).isoformat()
            elif name == "valid_from" and value is None:
                value = ""
            elif i in json_indexes and value is not None:
                value = json.dumps(value, sort_keys=True)
            result[name] = value
        return result

    return convert


def _expected_columns() -> dict[str, dict[str, str]]:
    types = {
        "TEXT": "text", "TIMESTAMPTZ": "timestamp with time zone",
        "DOUBLE": "double precision", "JSONB": "jsonb", "BOOLEAN": "boolean",
        "BIGINT": "bigint", "SMALLINT": "smallint",
    }
    tables: dict[str, dict[str, str]] = {}
    for line in _postgres_schema().splitlines():
        words = line.strip().split()
        if words[:5] == ["CREATE", "TABLE", "IF", "NOT", "EXISTS"]:
            table = tables[words[5]] = {}
        elif len(words) > 1 and words[1].rstrip(",") in types:
            table[words[0]] = types[words[1].rstrip(",")]
    return tables


class PostgresLedger(BitemporalLedger):
    """Native PostgreSQL storage for the shared RI ledger operations."""

    _known_valid_start = "valid_from IS NOT NULL"

    def __init__(self, dsn: str, *, schema: str = "public") -> None:
        import psycopg
        from psycopg import sql

        self._lock = RLock()
        self._db_path = "postgresql"
        self._in_transaction = False
        self._rollback_only = False
        self._legacy_unbound_historical = False
        self._con = psycopg.connect(dsn, autocommit=True, row_factory=_ledger_rows, connect_timeout=3)
        try:
            self._con.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            with self.transaction():
                self._ensure_schema(schema)
        except BaseException:
            self.close()
            raise

    def _ensure_schema(self, schema: str) -> None:
        actual: dict[str, dict[str, str]] = {
            row["table_name"]: {}
            for row in self._execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = ?", (schema,),
            ).fetchall()
        }
        for row in self._execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = ?",
            (schema,),
        ).fetchall():
            actual.setdefault(row["table_name"], {})[row["column_name"]] = row["data_type"]
        if not actual:
            for statement in _postgres_schema().split(";"):
                if statement.strip():
                    self._execute(statement)
            return
        key = self._execute(
            "SELECT array_agg(k.column_name::text ORDER BY k.ordinal_position) AS columns "
            "FROM information_schema.table_constraints c "
            "JOIN information_schema.key_column_usage k USING (constraint_catalog, constraint_schema, constraint_name, table_catalog, table_schema, table_name) "
            "WHERE c.table_schema = ? AND c.table_name = 'beliefs' AND c.constraint_type = 'PRIMARY KEY'",
            (schema,),
        ).fetchone()
        current = self._execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = ? AND tablename = 'beliefs' "
            "AND indexname = 'idx_belief_current'", (schema,),
        ).fetchone()
        if (actual != _expected_columns() or key["columns"] != ["belief_id", "system_from"]
                or not current or not all(part in current["indexdef"] for part in
                    ("CREATE UNIQUE INDEX", "(belief_id)", "WHERE (system_to IS NULL)"))):
            raise IncompatibleLedgerError("PostgreSQL schema is incompatible. Use a fresh dedicated RI schema.")

    @property
    def _connection_in_transaction(self) -> bool:
        from psycopg.pq import TransactionStatus
        return self._con.info.transaction_status != TransactionStatus.IDLE

    def _begin_transaction(self) -> None:
        self._execute("BEGIN ISOLATION LEVEL READ COMMITTED")
        try:
            self._execute("SELECT pg_advisory_xact_lock(hashtext('ri_ledger_writer:' || current_schema()))")
        except BaseException:
            if self._connection_in_transaction:
                self._execute("ROLLBACK")
            raise

    def _execute(self, statement: str, params=()):
        return self._con.execute(statement.replace("?", "%s"), params)

    def _execute_many(self, statement: str, values):
        with self._con.cursor() as cursor:
            cursor.executemany(statement.replace("?", "%s"), values)

    def _table_exists(self, name: str) -> bool:
        return self._execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema=current_schema() "
            "AND table_name = ?", (name,),
        ).fetchone() is not None

    @staticmethod
    def _encode_json(value, **options):
        from psycopg.types.json import Jsonb
        return Jsonb(value)

    @staticmethod
    def _stored_valid_start(start: str) -> str | None:
        return start or None

"""Product persistence parity, including actual PostgreSQL when provisioned."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest

from ri.adapter import Assertion
from ri.belief_dag import Belief, BitemporalLedger, BeliefDAG, IncompatibleLedgerError, LedgerBinding
from ri.derivation import DerivationRegistry, RuleSpec
from ri.derived_engine import DerivedBeliefEngine
from ri.postgres_ledger import PostgresLedger
from ri.revalidate import RevalidationEngine

JAN = "2026-01-01T00:00:00+00:00"
FEB = "2026-02-01T00:00:00+00:00"
MAR = "2026-03-01T00:00:00+00:00"


@pytest.fixture(params=["sqlite", "postgres"])
def backend(request, tmp_path):
    if request.param == "sqlite":
        yield lambda: BitemporalLedger(tmp_path / "ledger.db")
        return
    url = os.environ.get("RI_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("No explicitly isolated PostgreSQL fixture")
    from psycopg import connect, sql
    from psycopg.conninfo import conninfo_to_dict

    cfg = conninfo_to_dict(url)
    if (cfg.get("host"), cfg.get("port"), cfg.get("dbname")) != ("127.0.0.1", "55471", "ri_product_parity"):
        pytest.fail("The dedicated parity database was not selected")
    with connect(url, autocommit=True) as admin:
        schema = "parity_" + uuid4().hex
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield lambda: PostgresLedger(url, schema=schema)
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def bound_engine(ledger):
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)
    engine.load_from_ledger()
    return engine, dag


def claim():
    return Assertion("a", "a", "a.py", "component", "exists")


def binding():
    return LedgerBinding("test", "corpus", "graphify", "0.9.129", "ri-canonical-v3", {}, "sha1", "sha1")


def test_temporal_history_and_native_constraints(backend):
    ledger = backend()
    try:
        belief = Belief("b", "A claim", 1.0, frozenset(), "", None, JAN, None, "CURRENT")
        ledger.upsert(belief, system_time=JAN)
        assert ledger.as_of_valid_time(JAN) == []
        ledger.upsert(replace(belief, valid_from=FEB, valid_to=MAR), system_time=JAN)
        rows = ledger.history("b")
        assert rows[0]["valid_from"] == ""
        assert rows[0]["system_to"] == "2026-01-01T00:00:00.000001+00:00"
        assert len(ledger.as_of_valid_time("2026-02-01T05:30:00+05:30")) == 1
        assert ledger.as_of_valid_time(MAR) == []
        with pytest.raises(Exception, match="(?i)unique|duplicate"):
            with ledger.transaction():
                ledger._execute(
                    "INSERT INTO beliefs SELECT belief_id, description, confidence, evidence_ids, "
                    "valid_from, valid_to, ?, NULL, status, parent_belief_ids "
                    "FROM beliefs WHERE system_to IS NULL",
                    (MAR,),
                )
        ledger.retract("b", valid_to=FEB)
        final = ledger.history("b")
        assert len(final) == 3
        assert final[1]["valid_from"] == FEB and final[1]["valid_to"] == MAR
        assert final[2]["valid_from"] == "" and final[2]["valid_to"] == FEB
    finally:
        ledger.close()


@pytest.mark.parametrize("fault", ["save_assertions", "upsert", "update_snapshot_lineage", "stage_updates"])
def test_fault_rolls_back_lineage_and_memory(backend, monkeypatch, fault):
    ledger = backend()
    try:
        engine, dag = bound_engine(ledger)
        engine.bootstrap([claim()], binding=binding())
        head = ledger.get_binding()
        before = (dict(engine.current_assertions), dag.stats(), ledger.history(dag.all_beliefs()[0].belief_id))

        def fail_after(original):
            def run(*args, **kwargs):
                original(*args, **kwargs)
                raise RuntimeError(f"Injected {fault}")
            return run

        target = dag if fault == "stage_updates" else ledger
        with monkeypatch.context() as patch:
            patch.setattr(target, fault, fail_after(getattr(target, fault)))
            with pytest.raises(RuntimeError, match="Injected"):
                engine.reconcile_evidence([], valid_time=FEB, expected_binding=head, snapshot_hash="sha2")
        assert ledger.get_binding() == head
        assert dict(engine.current_assertions) == before[0]
        assert dag.stats() == before[1]
        assert ledger.history(dag.all_beliefs()[0].belief_id) == before[2]
        reopened = backend()
        try:
            loaded, _ = bound_engine(reopened)
            assert loaded.current_assertions == engine.current_assertions
        finally:
            reopened.close()
    finally:
        ledger.close()


def test_derived_recovery_preserves_explicit_valid_interval(backend):
    ledger = backend()
    engine, dag = bound_engine(ledger)
    item = claim()
    registry = DerivationRegistry()
    registry.register(RuleSpec("derived:explicit", "DIRECT_EXACT", {}, frozenset([item.evidence_id]), frozenset()))
    derived = DerivedBeliefEngine(engine, registry)
    engine.bootstrap([item], valid_time=JAN)
    derived.bootstrap_derived()
    assert not ledger.is_derived_pending()
    engine.reconcile_evidence([], valid_time=FEB, valid_to=MAR)
    assert ledger.derived_pending_interval() == (FEB, MAR)
    assert ledger.is_derived_pending()
    ledger.close()

    ledger = backend()
    try:
        engine, dag = bound_engine(ledger)
        derived = DerivedBeliefEngine(engine, DerivationRegistry())
        derived.restore_from_ledger()
        assert not derived.is_pending and derived.last_error is None
        assert not engine.current_assertions
        history = ledger.history("derived:explicit")
        assert [(row["status"], row["valid_from"], row["valid_to"]) for row in history] == [
            ("CURRENT", JAN, None), ("INVALIDATED", JAN, FEB), ("INVALIDATED", FEB, MAR),
        ]
    finally:
        ledger.close()


def test_caller_transactions_and_parallel_writers(backend):
    ledger = backend()
    try:
        ledger.set_binding(binding())
        ledger._execute("BEGIN")
        with pytest.raises(RuntimeError, match="Caller-owned"):
            ledger.update_snapshot_lineage("rejected")
        assert ledger.get_binding().snapshot_sequence == 1
        ledger._execute("ROLLBACK")
        with pytest.raises(RuntimeError, match="rollback-only"):
            with ledger.transaction():
                try:
                    with ledger.transaction():
                        ledger.update_snapshot_lineage("aborted")
                        raise ValueError("abort")
                except ValueError:
                    pass
        assert ledger.get_binding().snapshot_sequence == 1

        def advance(i):
            writer = backend()
            try:
                return writer.update_snapshot_lineage(f"snapshot-{i}").snapshot_sequence
            finally:
                writer.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            sequences = list(pool.map(advance, range(8)))
        assert sorted(sequences) == list(range(2, 10))
        assert ledger.get_binding().snapshot_sequence == 9
    finally:
        ledger.close()


def test_postgres_rejects_incompatible_schema_without_ddl():
    url = os.environ.get("RI_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("No explicitly isolated PostgreSQL fixture")
    from psycopg import connect, sql

    schema = "parity_" + uuid4().hex
    with connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            admin.execute(sql.SQL("CREATE TABLE {}.beliefs (old_id text)").format(sql.Identifier(schema)))
            with pytest.raises(IncompatibleLedgerError, match="incompatible"):
                PostgresLedger(url, schema=schema)
            assert admin.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s",
                                 (schema,)).fetchall() == [("beliefs",)]
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

def test_postgres_fastapi_bootstrap_and_restart(tmp_path, monkeypatch):
    test_url = os.environ.get("RI_TEST_POSTGRES_URL")
    if not test_url:
        pytest.skip("No explicitly isolated PostgreSQL fixture")
    from fastapi.testclient import TestClient
    from psycopg import connect, sql
    from psycopg.conninfo import conninfo_to_dict
    from ri.app import create_app

    cfg = conninfo_to_dict(test_url)
    assert (cfg.get("host"), cfg.get("port"), cfg.get("dbname")) == (
        "127.0.0.1", "55471", "ri_product_parity",
    )
    name = "parity_api_" + uuid4().hex
    app_url = urlunsplit(urlsplit(test_url)._replace(path="/" + name))
    with connect(test_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            monkeypatch.setenv("RI_DATABASE_URL", app_url)
            corpus = tmp_path / "corpus"
            corpus.mkdir()
            (corpus / "module_a.py").write_text("def check():\\n    return 1\\n", encoding="utf-8")
            app = create_app(codebase_path=corpus)
            with TestClient(app) as api:
                assert api.get("/api/status").json()["db_path"] == "postgresql"
                bootstrap = api.post("/api/bootstrap")
                assert bootstrap.status_code == 200, bootstrap.text
                evidence = api.get("/api/assertions").json()
                assert evidence
                unchanged = api.post("/api/reconcile", json={"changed_file": "module_a.py"})
                assert unchanged.status_code == 200, unchanged.text
                assert unchanged.json()["invalidated_count"] == 0
            restarted = create_app(codebase_path=corpus)
            with TestClient(restarted) as api:
                assert api.get("/api/assertions").json() == evidence
                assert api.get("/api/status").json()["derived_pending"] is False
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))

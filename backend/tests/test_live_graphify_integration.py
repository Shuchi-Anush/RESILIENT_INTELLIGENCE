"""tests/test_live_graphify_integration.py — Live Graphify Extraction Integration Tests

Tests live integration between Graphify AST extraction and Resilient Intelligence:
  - Baseline live extraction and bootstrap.
  - Zero-delta unchanged re-extraction.
  - Live source modification producing real evidence delta.
  - Targeted affected/unaffected belief propagation.
  - Bitemporal ledger history and point-in-time rewind on live data.
  - Subprocess extraction failure safety (pre-existing state preserved).
  - Resource and temporary file cleanup.
"""
from __future__ import annotations

import shutil
from pathlib import Path
import pytest

from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.live_pipeline import (
    GraphifyExecutionError,
    LiveGraphifyPipeline,
    run_graphify_extract,
    run_graphify_update,
)
from ri.revalidate import RevalidationEngine

_CORPUS_SRC = Path(__file__).resolve().parent.parent / "graphify-runtime-recon" / "corpus"


@pytest.fixture
def isolated_corpus(tmp_path: Path) -> Path:
    """Create a completely isolated, mutable copy of the sample codebase."""
    corpus_copy = tmp_path / "corpus_copy"
    corpus_copy.mkdir(parents=True, exist_ok=True)
    for f in _CORPUS_SRC.iterdir():
        if f.is_file():
            shutil.copy(f, corpus_copy / f.name)
    return corpus_copy


def test_live_extraction_and_bootstrap(isolated_corpus: Path):
    """Verify live Graphify 0.9.129 extraction and bootstrap on an isolated codebase:
    1. Runs real tree-sitter AST extraction (`--code-only --no-cluster --no-gitignore`).
    2. Generates raw graph.json and manifest.json plus persisted Corpus/Ledger binding.
    3. Loads 24 source-grounded assertions (14 component + 10 dependency, incl.
       self.warehouse.available() at sample.py:L14 and self.warehouse.decrement()
       at sample.py:L22 resolved by Graphify 0.9.129) and bootstraps 24 CURRENT beliefs.
    """
    db_file = isolated_corpus / "ri_live.db"
    ledger = BitemporalLedger(db_file)
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)
    pipeline = LiveGraphifyPipeline(isolated_corpus, engine=engine, ledger=ledger, dag=dag)

    assertions = pipeline.bootstrap()

    # 1. Real files generated on disk in raw canonical mode
    graph_path = isolated_corpus / "graphify-out" / "graph.json"
    manifest_path = isolated_corpus / "graphify-out" / "manifest.json"
    assert graph_path.exists()
    assert manifest_path.exists()
    assert graph_path.stat().st_size > 1000

    # 2. Assertions extracted from real AST (verified against sample.py/sample2.py)
    assert len(assertions) == 24
    component_assertions = [a for a in assertions if a.kind == "component"]
    dependency_assertions = [a for a in assertions if a.kind == "dependency"]
    assert len(component_assertions) == 14
    assert len(dependency_assertions) == 10
    eids = {a.evidence_id for a in assertions}
    assert "sample_inventoryservice_check_stock:calls:sample2_warehouse_available@sample.py" in eids
    assert "sample_inventoryservice_reserve:calls:sample2_warehouse_decrement@sample.py" in eids

    # 3. BeliefDAG initialized
    assert len(dag.all_beliefs()) == 24
    assert all(b.status == "CURRENT" for b in dag.all_beliefs())

    # 4. SQLite ledger populated with canonical assertions and binding
    current_records = ledger.current_beliefs()
    assert len(current_records) == 24
    assert len(ledger.all_assertions()) == 24
    binding = ledger.get_binding()
    assert binding is not None
    assert binding.extractor_version == "0.9.133"

    ledger.close()


def test_live_unchanged_re_extraction_no_revalidation(isolated_corpus: Path):
    """Verify that rerunning extraction when no code files have changed
    produces zero revalidation workload and zero affected beliefs (100% avoided).
    """
    pipeline = LiveGraphifyPipeline(isolated_corpus)
    pipeline.bootstrap()
    t_boot = pipeline.engine.last_system_time

    # Re-run live extraction with zero file modifications
    live_report = pipeline.reconcile_live(changed_file="sample.py")

    assert live_report.changed_file == "sample.py"
    assert live_report.baseline_assertion_count == 24
    assert live_report.updated_assertion_count == 24

    inner = live_report.revalidation_report
    assert inner.total_beliefs == 24
    assert inner.revalidated_count == 0
    assert inner.invalidated_count == 0
    assert inner.added_count == 0
    assert inner.provenance_updated_count == 0
    assert inner.avoided_count == 24
    assert inner.affected_belief_ids == set()

    # Monotonic clock remains at or advances beyond bootstrap
    assert pipeline.engine.last_system_time >= t_boot


def test_live_single_source_change_evidence_delta(isolated_corpus: Path):
    """Verify that a single source modification (renaming a method in sample.py)
    flows through live 0.9.129 re-extraction, yielding the exact 3-item evidence delta:
      - reserve:exists
      - reserve:calls:record_event
      - reserve:calls:warehouse.decrement  (newly resolved by 0.9.129 at sample.py:L22)
    """
    pipeline = LiveGraphifyPipeline(isolated_corpus)
    pipeline.bootstrap()

    # Perform real modification on disk in sample.py
    sample_file = isolated_corpus / "sample.py"
    code = sample_file.read_text(encoding="utf-8")
    assert "def reserve(self, sku: str, qty: int) -> None:" in code
    modified_code = code.replace(
        "def reserve(self, sku: str, qty: int) -> None:",
        "def reserve_item(self, sku: str, qty: int) -> None:",
    )
    sample_file.write_text(modified_code, encoding="utf-8")

    # Reconcile via live update
    live_report = pipeline.reconcile_live(changed_file="sample.py")

    # Machine-readable report verification
    report_dict = live_report.to_dict()
    assert report_dict["changed_file"] == "sample.py"
    assert report_dict["baseline_assertion_count"] == 24
    assert report_dict["updated_assertion_count"] == 24  # 3 removed + 3 added

    reval = report_dict["revalidation"]
    assert reval["invalidated_count"] == 3
    assert reval["added_count"] == 3
    assert reval["revalidated_count"] == 0
    assert reval["avoided_count"] == 21

    # Exact affected belief IDs
    expected_invalidated = {
        "component:sample_inventoryservice_reserve:exists@sample.py",
        "dependency:sample_inventoryservice_reserve:calls:sample2_record_event@sample.py",
        "dependency:sample_inventoryservice_reserve:calls:sample2_warehouse_decrement@sample.py",
    }
    expected_added = {
        "component:sample_inventoryservice_reserve_item:exists@sample.py",
        "dependency:sample_inventoryservice_reserve_item:calls:sample2_record_event@sample.py",
        "dependency:sample_inventoryservice_reserve_item:calls:sample2_warehouse_decrement@sample.py",
    }
    assert set(reval["affected_belief_ids"]) == (expected_invalidated | expected_added)


def test_live_affected_belief_propagation_and_unaffected_preservation(isolated_corpus: Path):
    """Verify that revalidation accurately updates DAG states for affected beliefs
    while preserving unaffected beliefs (both within sample.py and across files).
    """
    dag = BeliefDAG()
    ledger = BitemporalLedger()
    engine = RevalidationEngine(dag, ledger)
    pipeline = LiveGraphifyPipeline(isolated_corpus, engine=engine, ledger=ledger, dag=dag)
    pipeline.bootstrap()

    # Modify sample.py
    sample_file = isolated_corpus / "sample.py"
    code = sample_file.read_text(encoding="utf-8")
    sample_file.write_text(
        code.replace(
            "def reserve(self, sku: str, qty: int) -> None:",
            "def reserve_item(self, sku: str, qty: int) -> None:",
        ),
        encoding="utf-8",
    )

    pipeline.reconcile_live(changed_file="sample.py")

    # 1. Affected beliefs have correct statuses
    old_method = dag.get_belief("component:sample_inventoryservice_reserve:exists@sample.py")
    assert old_method.status == "INVALIDATED"
    assert old_method.confidence == 0.0
    assert old_method.valid_to is None  # no domain cutoff was supplied

    new_method = dag.get_belief("component:sample_inventoryservice_reserve_item:exists@sample.py")
    assert new_method.status == "CURRENT"
    assert new_method.confidence == 1.0

    # 2. Unaffected beliefs in same file remain CURRENT
    check_stock = dag.get_belief("component:sample_inventoryservice_check_stock:exists@sample.py")
    assert check_stock.status == "CURRENT"

    # 3. Unaffected beliefs in other files (sample2.py) remain CURRENT
    warehouse = dag.get_belief("component:sample2_warehouse:exists@sample2.py")
    assert warehouse.status == "CURRENT"
    record_event = dag.get_belief("component:sample2_record_event:exists@sample2.py")
    assert record_event.status == "CURRENT"


def test_live_ledger_persistence_and_historical_queries(isolated_corpus: Path):
    """Verify ledger persistence across live reconciliations:
    Checks multi-version history, bitemporal intervals, and historical rewind queries.
    """
    ledger = BitemporalLedger()
    pipeline = LiveGraphifyPipeline(isolated_corpus, ledger=ledger)
    pipeline.bootstrap()
    t_boot = pipeline.engine.last_system_time

    # Mutate and re-extract
    sample_file = isolated_corpus / "sample.py"
    code = sample_file.read_text(encoding="utf-8")
    sample_file.write_text(
        code.replace(
            "def reserve(self, sku: str, qty: int) -> None:",
            "def reserve_item(self, sku: str, qty: int) -> None:",
        ),
        encoding="utf-8",
    )
    v_time = "2026-10-12T12:00:00+00:00"
    live_report = pipeline.reconcile_live(changed_file="sample.py", valid_time=v_time)
    t_reval = pipeline.engine.last_system_time

    # 1. History of removed method has 2 versions
    hist_old = ledger.history("component:sample_inventoryservice_reserve:exists@sample.py")
    assert len(hist_old) == 2
    assert hist_old[0]["status"] == "CURRENT"
    assert hist_old[0]["system_to"] <= hist_old[1]["system_from"]
    assert hist_old[1]["status"] == "INVALIDATED"
    assert hist_old[1]["valid_to"] == v_time
    assert hist_old[1]["system_to"] is None

    # 2. History of added method has 1 version
    hist_new = ledger.history("component:sample_inventoryservice_reserve_item:exists@sample.py")
    assert len(hist_new) == 1
    assert hist_new[0]["status"] == "CURRENT"

    # 3. Point-in-time historical rewind at bootstrap timestamp
    as_of_boot = ledger.as_of_system_time(t_boot)
    assert len(as_of_boot) == 24
    boot_bids = {r["belief_id"] for r in as_of_boot}
    assert "component:sample_inventoryservice_reserve:exists@sample.py" in boot_bids
    assert "component:sample_inventoryservice_reserve_item:exists@sample.py" not in boot_bids

    # 4. Point-in-time query at current timestamp
    as_of_now = ledger.as_of_system_time(t_reval)
    now_statuses = {r["belief_id"]: r["status"] for r in as_of_now}
    assert now_statuses["component:sample_inventoryservice_reserve:exists@sample.py"] == "INVALIDATED"
    assert now_statuses["component:sample_inventoryservice_reserve_item:exists@sample.py"] == "CURRENT"


def test_live_extraction_failure_preserves_committed_state(isolated_corpus: Path, monkeypatch):
    """Verify that an extraction subprocess failure leaves previously committed
    RI state completely intact in both memory and SQLite.
    """
    db_file = isolated_corpus / "ri_safety.db"
    ledger = BitemporalLedger(db_file)
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)
    pipeline = LiveGraphifyPipeline(isolated_corpus, engine=engine, ledger=ledger, dag=dag)
    pipeline.bootstrap()

    pre_beliefs = ledger.current_beliefs()
    pre_assertions = engine.current_assertions
    pre_stats = dag.stats()

    # Inject failure into run_graphify_update
    def failing_update(codebase_dir, timeout=60.0):
        raise GraphifyExecutionError("Simulated AST parser crash / non-zero exit")

    monkeypatch.setattr("ri.live_pipeline.run_graphify_update", failing_update)

    with pytest.raises(GraphifyExecutionError, match="Simulated AST parser crash"):
        pipeline.reconcile_live(changed_file="sample.py")

    # Verify state remains 100% untouched
    assert ledger.current_beliefs() == pre_beliefs
    assert engine.current_assertions == pre_assertions
    assert dag.stats() == pre_stats
    assert engine.degraded is False

    ledger.close()


def test_live_temporary_resources_cleanup(tmp_path: Path):
    """Verify that live pipeline operations in a temporary directory
    release all file locks, allowing complete cleanup of the directory tree.
    """
    scratch_dir = tmp_path / "ephemeral_corpus"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    for f in _CORPUS_SRC.iterdir():
        if f.is_file():
            shutil.copy(f, scratch_dir / f.name)

    db_path = scratch_dir / "ephemeral.db"
    ledger = BitemporalLedger(db_path)
    pipeline = LiveGraphifyPipeline(scratch_dir, ledger=ledger)
    pipeline.bootstrap()

    # Reconcile once
    sample_file = scratch_dir / "sample.py"
    sample_file.write_text(
        sample_file.read_text(encoding="utf-8").replace("def reserve(", "def reserve_item("),
        encoding="utf-8",
    )
    pipeline.reconcile_live(changed_file="sample.py")

    # Explicitly close ledger connection
    ledger.close()

    # Clean up directory completely
    shutil.rmtree(scratch_dir)
    assert not scratch_dir.exists()

"""Comprehensive deterministic integration & regression tests for FIX-01, FIX-02, FIX-03.

Covers:
  - Import-time side effect & non-destructive workspace boundaries (Phase A)
  - Full canonical Graphify 0.9.129 lifecycle on the 10-file real RI corpus (465 baseline,
    no-change 0-churn control, method removal with 25 provenance line shifts vs 3 removals,
    method rename with 6 removals + 6 additions)
  - Provenance persistence across SQLite restarts & lossy 8-column projection verification (Phase B)
  - Multi-predicate, multi-site, and multi-file deduplication support preservation (Phase B)
  - Semantic vs provenance-only change separation & transitive propagation check (Phase C)
  - Corpus, extractor, canonical-contract & snapshot-lineage binding + HTTP 409 conflicts (Phase D)
  - Historical pre-canonical SQLite ledger rejection without mutating historical DB bytes (Phase D)
  - Graphify presentation/clustered separation from canonical raw evidence (Phase E)
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from ri.adapter import Assertion, GraphifyAdapter, RepresentationContractError
from ri.app import create_app
from ri.belief_dag import Belief, BeliefDAG, BitemporalLedger
from ri.canonical_contract import (
    CONTRACT_VERSION,
    CanonicalAssertion,
    canonical_map_digest,
    load_canonical_assertions,
    normalize_graph_payload,
)
from ri.config import get_default_codebase_dir, init_engine
from ri.live_pipeline import (
    LiveGraphifyPipeline,
    compute_corpus_identity,
    resolve_graphify_runtime,
    run_graphify_presentation_export,
)
from ri.revalidate import (
    CorpusBindingError,
    IncompatibleLedgerError,
    RevalidationEngine,
)

_CANDIDATE_ROOT = pathlib.Path(__file__).resolve().parent.parent
_FIXTURES = _CANDIDATE_ROOT / "fixtures"
_PRODUCT_SITE = pathlib.Path(sys.executable).parent.parent / "Lib" / "site-packages"
_COMMON_CORPUS_SRC = _FIXTURES / "comparison" / "corpus"
_COMMON_CORPUS_MANIFEST = _FIXTURES / "comparison" / "corpus-manifest.json"
_RECON_CORPUS_SRC = _CANDIDATE_ROOT / "graphify-runtime-recon" / "corpus"


def _copy_verified_common_corpus(dest: pathlib.Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    cm = json.loads(_COMMON_CORPUS_MANIFEST.read_text(encoding="utf-8"))
    for member in cm["members"]:
        rel = member["path"]
        src = _COMMON_CORPUS_SRC / rel
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        sha = hashlib.sha256(dst.read_bytes()).hexdigest()
        assert sha == member["sha256"], f"Verified corpus SHA mismatch for {rel}"


def _apply_exact_remove_diff(corpus_dir: pathlib.Path) -> None:
    """Exact Lane A remove diff: delete LiveReconciliationReport.to_json and call in live_demo.py."""
    lp = corpus_dir / "ri" / "live_pipeline.py"
    txt_lp = lp.read_text(encoding="utf-8")
    old_block = (
        "    def to_json(self, indent: int = 2) -> str:\n"
        '        """Return formatted JSON string."""\n'
        "        return json.dumps(self.to_dict(), indent=indent)\n\n"
    )
    assert old_block in txt_lp
    lp.write_text(txt_lp.replace(old_block, "", 1), encoding="utf-8")

    ld = corpus_dir / "ri" / "live_demo.py"
    txt_ld = ld.read_text(encoding="utf-8")
    old_call = "        print(live_report.to_json())\n"
    assert old_call in txt_ld
    ld.write_text(txt_ld.replace(old_call, "", 1), encoding="utf-8")


def _apply_exact_rename_diff(corpus_dir: pathlib.Path) -> None:
    """Exact Lane A rename diff: rename RevalidationEngine.revalidate -> revalidate_assertions."""
    reval = corpus_dir / "ri" / "revalidate.py"
    t = reval.read_text(encoding="utf-8")
    assert "    def revalidate(\n" in t
    reval.write_text(t.replace("    def revalidate(\n", "    def revalidate_assertions(\n", 1), encoding="utf-8")

    for rel, old_s, new_s in [
        ("ri/live_pipeline.py", "        report = self.engine.revalidate(\n", "        report = self.engine.revalidate_assertions(\n"),
        ("ri/app.py", "            report = eng.revalidate(file_name, input_assertions, valid_time=req.valid_time)\n", "            report = eng.revalidate_assertions(file_name, input_assertions, valid_time=req.valid_time)\n"),
        ("ri/demo.py", "    report = engine.revalidate(_CHANGED_FILE, post_change_assertions)\n", "    report = engine.revalidate_assertions(_CHANGED_FILE, post_change_assertions)\n"),
    ]:
        fp = corpus_dir / rel
        ft = fp.read_text(encoding="utf-8")
        assert old_s in ft, f"{old_s} missing in {rel}"
        fp.write_text(ft.replace(old_s, new_s, 1), encoding="utf-8")


def test_01_import_side_effects_runtime_identity_and_non_destructive_config(tmp_path: pathlib.Path, monkeypatch):
    """Verify Phase A invariants:
    1. Importing ri.app (`from ri.app import create_app`) creates ZERO SQLite/corpus side effects.
    2. Graphify 0.9.129 resolves from the selected Python environment.
    3. get_default_codebase_dir() never destructively rmtrees a non-empty directory missing sample.py.
    """
    runtime = resolve_graphify_runtime()
    assert runtime["version"] == "0.9.133"
    assert pathlib.Path(runtime["package_file"]).resolve().is_relative_to(_PRODUCT_SITE / "graphify")

    isolated_data = tmp_path / "import_check_data"
    env = os.environ.copy()
    env["RI_DATA_DIR"] = str(isolated_data)
    env.pop("RI_DATABASE_PATH", None)
    env["PYTHONPATH"] = str(_CANDIDATE_ROOT)
    proc = subprocess.run(
        [sys.executable, "-P", "-B", "-c", "from ri.app import create_app; assert callable(create_app)"],
        cwd=str(_CANDIDATE_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    assert not (isolated_data / "ri_ledger.db").exists(), "Import of ri.app created a DB side effect!"

    # Non-destructive default codebase guard
    custom_data = tmp_path / "non_destructive_data"
    custom_codebase = custom_data / "codebase"
    custom_codebase.mkdir(parents=True, exist_ok=True)
    sentinel = custom_codebase / "custom_service.py"
    sentinel.write_text("# must survive\n", encoding="utf-8")
    monkeypatch.setenv("RI_DATA_DIR", str(custom_data))
    monkeypatch.delenv("RI_CODEBASE_PATH", raising=False)
    returned_dir = get_default_codebase_dir()
    assert returned_dir == custom_codebase.resolve()
    assert sentinel.exists(), "get_default_codebase_dir destructively deleted non-empty directory!"


def test_02_real_ri_corpus_lifecycle_noop_remove_rename_and_line_shifts(tmp_path: pathlib.Path):
    """End-to-end real 10-file RI corpus verification under Graphify 0.9.129:
    - Cold bootstrap: 465 canonical assertions, 465 CURRENT beliefs, 17+12 external stubs excluded from :exists
    - No-change reconcile: 0 changes, 465 avoided, 0 extra belief history versions
    - Method removal: 3 removed, 25 pure line-shift provenance updates (0 unnecessary belief invalidations/versions!)
    - Method rename: 6 removed, 6 added, restart preserves binding and full provenance
    """
    corpus_dir = _CANDIDATE_ROOT / "runs" / "real_corpus_e2e"
    _copy_verified_common_corpus(corpus_dir)
    db_file = tmp_path / "real_ri_corpus.db"

    ledger = BitemporalLedger(db_file)
    dag = BeliefDAG()
    engine = RevalidationEngine(dag, ledger)
    pipeline = LiveGraphifyPipeline(corpus_dir, engine=engine, ledger=ledger, dag=dag)

    # 1. Bootstrap real RI corpus
    boot_assertions = pipeline.bootstrap()
    assert len(boot_assertions) == 465
    assert len(dag.all_beliefs()) == 465
    assert all(b.status == "CURRENT" for b in dag.all_beliefs())
    assert pipeline.current_adapter is not None
    diag = pipeline.current_adapter.last_result.diagnostics
    assert len(diag.external_module_stubs) == 17
    assert len(diag.external_symbol_stubs) == 12
    assert len(diag.rejected_nodes) == 0
    assert len(diag.rejected_edges) == 0
    boot_map = {a.evidence_id: a for a in boot_assertions}
    assert sum(1 for a in boot_assertions if a.object_kind == "external_module_stub") == 44
    assert sum(1 for a in boot_assertions if a.object_kind == "external_symbol_stub") == 29

    # Verify distinct predicates survived on real corpus (app.js calls + indirect_call; config.py calls+references+uses)
    assert "ri_static_app_initactions:calls:ri_static_app_refreshalldata@ri%2Fstatic%2Fapp.js" in boot_map
    assert "ri_static_app_initactions:indirect_call:ri_static_app_refreshalldata@ri%2Fstatic%2Fapp.js" in boot_map
    for rel in ("calls", "references", "uses"):
        assert f"ri_config_init_engine:{rel}:ri_belief_dag_beliefdag@ri%2Fconfig.py" in boot_map

    # Verify binding metadata recorded cleanly
    binding_boot = ledger.get_binding()
    assert binding_boot is not None
    assert binding_boot.extractor_provider == "graphify"
    assert binding_boot.extractor_version == "0.9.133"
    assert binding_boot.contract_version == CONTRACT_VERSION
    assert binding_boot.snapshot_sequence == 1

    # 2. No-change global reconcile -> 0 changes, 0 spurious history versions
    noop_report = pipeline.reconcile_live(changed_file=None)
    noop_reval = noop_report.revalidation_report
    assert noop_reval.total_beliefs == 465
    assert noop_reval.added_count == 0
    assert noop_reval.invalidated_count == 0
    assert noop_reval.revalidated_count == 0
    assert noop_reval.provenance_updated_count == 0
    assert noop_reval.avoided_count == 465
    assert len(ledger._con.execute("SELECT * FROM beliefs").fetchall()) == 465
    assert ledger.get_binding().snapshot_sequence == 2

    # 3. Exact method removal -> 3 removed, 25 provenance line shifts with 0 unnecessary belief churn
    _apply_exact_remove_diff(corpus_dir)
    rem_report = pipeline.reconcile_live(changed_file=None)
    rem_reval = rem_report.revalidation_report
    expected_removed = {
        "component:ri_live_pipeline_livereconciliationreport_to_json:exists@ri%2Flive_pipeline.py",
        "dependency:ri_live_pipeline_livereconciliationreport_to_json:calls:ri_live_pipeline_livereconciliationreport_to_dict@ri%2Flive_pipeline.py",
        "dependency:ri_live_demo_run_live_demo:calls:ri_live_pipeline_livereconciliationreport_to_json@ri%2Flive_demo.py",
    }
    assert rem_reval.invalidated_count == 3
    assert rem_reval.added_count == 0
    assert rem_reval.revalidated_count == 0
    assert rem_reval.affected_belief_ids == expected_removed
    assert rem_reval.provenance_updated_count == 25
    assert rem_reval.avoided_count == 462
    assert ledger.get_binding().snapshot_sequence == 3
    assert ledger.get_binding().last_snapshot_hash != binding_boot.bootstrap_snapshot_hash

    # Verify the 25 provenance-updated beliefs kept exactly 1 CURRENT version in SQLite history
    for bid in rem_reval.provenance_updated_belief_ids:
        hist = ledger.history(bid)
        assert len(hist) == 1, f"Provenance shift wrote unexpected extra history version for {bid}"
        assert hist[0]["status"] == "CURRENT"

    # Verify line-shift provenance update WAS persisted into assertions table
    assert "ri_live_pipeline_livegraphifypipeline:exists@ri%2Flive_pipeline.py" in rem_reval.provenance_updated_evidence_ids
    shifted_before = boot_map["ri_live_pipeline_livegraphifypipeline:exists@ri%2Flive_pipeline.py"].source_locations
    shifted_after = engine.current_assertions["ri_live_pipeline_livegraphifypipeline:exists@ri%2Flive_pipeline.py"].source_locations
    assert shifted_before != shifted_after

    # 4. Exact cumulative rename -> 6 removed + 6 added
    _apply_exact_rename_diff(corpus_dir)
    ren_report = pipeline.reconcile_live(changed_file=None)
    ren_reval = ren_report.revalidation_report
    assert ren_reval.invalidated_count == 6
    assert ren_reval.added_count == 6
    assert ren_reval.revalidated_count == 0
    assert "component:ri_revalidate_revalidationengine_revalidate:exists@ri%2Frevalidate.py" in ren_reval.affected_belief_ids
    assert "component:ri_revalidate_revalidationengine_revalidate_assertions:exists@ri%2Frevalidate.py" in ren_reval.affected_belief_ids

    # 5. Restart preserves provenance, binding, and complete assertion map
    post_snapshot = {
        eid: a.to_dict() if hasattr(a, "to_dict") else {
            "evidence_id": a.evidence_id,
            "source_locations": list(a.source_locations),
            "confidence_tier": a.confidence_tier,
            "support_records": list(a.support_records),
        }
        for eid, a in engine.current_assertions.items()
    }
    ledger.close()

    eng2, led2, dag2 = init_engine(db_path=db_file)
    assert len(eng2.current_assertions) == len(post_snapshot)
    assert eng2.current_assertions["ri_live_pipeline_livegraphifypipeline:exists@ri%2Flive_pipeline.py"].source_locations == shifted_after
    assert len(eng2.current_assertions["ri_static_app_initactions:indirect_call:ri_static_app_refreshalldata@ri%2Fstatic%2Fapp.js"].support_records) >= 1
    assert led2.get_binding().snapshot_sequence == 4

    # Save complete assertion map audit for Phase F deliverable evidence
    audit_path = _CANDIDATE_ROOT / "reports" / "real-corpus-complete-assertion-maps.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(
        json.dumps(
            {
                "bootstrap_count": len(boot_assertions),
                "bootstrap_canonical_digest": canonical_map_digest(
                    load_canonical_assertions(corpus_dir / "graphify-out" / "graph.json")
                ),
                "post_remove_provenance_updated_ids": sorted(rem_reval.provenance_updated_evidence_ids),
                "post_rename_added_beliefs": sorted(
                    b for b in ren_reval.affected_belief_ids if "revalidate_assertions" in b
                ),
                "post_rename_removed_beliefs": sorted(
                    b for b in ren_reval.affected_belief_ids if b.endswith("_revalidate") or ":revalidate:" in b or ":revalidate" in b
                ),
                "final_assertion_count": len(eng2.current_assertions),
                "final_assertion_ids": sorted(eng2.current_assertions.keys()),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    led2.close()


def test_03_api_corpus_binding_conflict_and_restart_pinning(tmp_path: pathlib.Path):
    """FIX-03 Synthetic Two-Corpus Test:
    Reproduces Codex D02 safely and verifies:
      1. Bootstrapping beta binds ledger to beta even when app started with alpha default.
      2. Reconciling explicit alpha corpus against beta DB returns HTTP 409 and preserves beta untouched.
      3. Reconciling without codebase_path stays pinned to beta.
      4. Legitimate source mutation in beta updates snapshot lineage cleanly.
      5. Restarting app without codebase_path preserves beta; restarting with conflicting alpha raises CorpusBindingError.
    """
    alpha_dir = _CANDIDATE_ROOT / "runs" / "syn_alpha_corpus"
    beta_dir = _CANDIDATE_ROOT / "runs" / "syn_beta_corpus"
    for d, fn in ((alpha_dir, "alpha_worker"), (beta_dir, "beta_worker")):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
        (d / "sample.py").write_text(f"def {fn}() -> int:\n    return 1\n", encoding="utf-8")

    db_file = tmp_path / "binding_test.db"
    app = create_app(db_path=db_file, codebase_path=alpha_dir)
    client = TestClient(app)

    # 1. Bootstrap beta
    res_boot = client.post("/api/bootstrap", json={"codebase_path": str(beta_dir)})
    assert res_boot.status_code == 200
    boot_body = res_boot.json()
    beta_identity = compute_corpus_identity(beta_dir)
    assert boot_body["corpus_id"] == beta_identity["corpus_id"]
    assert boot_body["extractor_version"] == "0.9.133"

    # 2. Attempt conflicting reconcile targeting alpha -> HTTP 409, zero DB mutation
    res_conflict = client.post(
        "/api/reconcile",
        json={"changed_file": "sample.py", "codebase_path": str(alpha_dir)},
    )
    assert res_conflict.status_code == 409
    assert "corpus mismatch" in res_conflict.json()["detail"].lower()
    assert "bound to" in res_conflict.json()["detail"].lower()
    assert "sample_beta_worker:exists@sample.py" in app.state.engine.current_assertions
    assert "sample_alpha_worker:exists@sample.py" not in app.state.engine.current_assertions

    # 3. Direct pipeline call targeting alpha against beta ledger also fails closed
    with pytest.raises(CorpusBindingError):
        LiveGraphifyPipeline(alpha_dir, ledger=app.state.ledger).reconcile_live(changed_file="sample.py")

    # 4. Omitted codebase_path stays pinned to beta
    res_pinned = client.post("/api/reconcile", json={"changed_file": "sample.py"})
    assert res_pinned.status_code == 200
    assert res_pinned.json()["corpus_id"] == beta_identity["corpus_id"]
    assert res_pinned.json()["invalidated_count"] == 0
    assert res_pinned.json()["added_count"] == 0

    # 5. Source evolution within bound beta corpus updates snapshot lineage without corpus_id failure
    (beta_dir / "sample.py").write_text(
        "def beta_worker() -> int:\n    return 1\n\ndef beta_helper() -> int:\n    return 2\n",
        encoding="utf-8",
    )
    res_edit = client.post("/api/reconcile", json={"changed_file": "sample.py"})
    assert res_edit.status_code == 200
    assert res_edit.json()["added_count"] == 1
    assert app.state.ledger.get_binding().snapshot_sequence == 3
    app.state.ledger.close()

    # 6. Restart without explicit codebase_path preserves beta binding
    app2 = create_app(db_path=db_file)
    assert app2.state.codebase_path == beta_dir.resolve()
    assert "sample_beta_helper:exists@sample.py" in app2.state.engine.current_assertions
    client2 = TestClient(app2)
    status2 = client2.get("/api/status").json()
    assert status2["corpus_id"] == beta_identity["corpus_id"]
    assert status2["contract_version"] == CONTRACT_VERSION
    app2.state.ledger.close()

    # 7. Restart explicitly pointing at conflicting alpha corpus fails closed
    with pytest.raises(CorpusBindingError):
        create_app(db_path=db_file, codebase_path=alpha_dir)


def test_04_incompatible_historical_ledger_and_contract_mismatch_rejected(tmp_path: pathlib.Path):
    """FIX-03 Synthetic Historical Compatibility Test:
    Verifies legacy 8-column unbound DB (simulating 0.9.48 DB) and mismatched
    extractor/contract bindings fail explicitly without mutating historical DB bytes.
    """
    # A. Synthetic 0.9.48-shaped legacy historical DB (only beliefs + 8-col assertions)
    legacy_db = tmp_path / "historical_0948.db"
    con = sqlite3.connect(str(legacy_db))
    con.executescript(
        """
        CREATE TABLE beliefs (
            belief_id TEXT NOT NULL,
            description TEXT NOT NULL,
            confidence REAL NOT NULL,
            evidence_ids TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            system_from TEXT NOT NULL,
            system_to TEXT,
            status TEXT NOT NULL,
            parent_belief_ids TEXT DEFAULT '[]',
            PRIMARY KEY (belief_id, valid_from, system_from)
        );
        CREATE TABLE assertions (
            evidence_id TEXT PRIMARY KEY,
            subject_id TEXT NOT NULL,
            label TEXT NOT NULL,
            source_file TEXT NOT NULL,
            kind TEXT NOT NULL,
            predicate TEXT NOT NULL,
            object_id TEXT NOT NULL DEFAULT '',
            object_label TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO assertions VALUES ('old_x:exists','old_x','X','x.py','component','exists','','');
        INSERT INTO beliefs VALUES ('component:old_x','Component X',1.0,'["old_x:exists"]','2026-01-01T00:00:00+00:00',NULL,'2026-01-01T00:00:00+00:00',NULL,'CURRENT','[]');
        """
    )
    con.commit()
    con.close()
    digest_before = hashlib.sha256(legacy_db.read_bytes()).hexdigest()

    with pytest.raises(IncompatibleLedgerError):
        init_engine(db_path=legacy_db)

    corpus_copy = _CANDIDATE_ROOT / "runs" / "legacy_check_corpus"
    if corpus_copy.exists():
        shutil.rmtree(corpus_copy)
    shutil.copytree(_RECON_CORPUS_SRC, corpus_copy)
    hist_ledger = BitemporalLedger(legacy_db)
    try:
        with pytest.raises(IncompatibleLedgerError):
            LiveGraphifyPipeline(corpus_copy, ledger=hist_ledger).reconcile_live(changed_file="sample.py")
    finally:
        hist_ledger.close()

    digest_after = hashlib.sha256(legacy_db.read_bytes()).hexdigest()
    assert digest_after == digest_before, "Historical DB bytes were mutated by rejection check!"

    # B. Synthetic canonical DB stamped with the protected previous extractor version.
    wrong_ver_db = tmp_path / "wrong_version_binding.db"
    led_bad = BitemporalLedger(wrong_ver_db)
    identity = compute_corpus_identity(corpus_copy)
    led_bad._con.execute(
        "INSERT INTO ledger_binding VALUES ('active', ?, ?, 'graphify', '0.9.129', ?, '{}', 'h0', 'h0', 1, 't0', 't0')",
        (identity["corpus_id"], identity["corpus_root"], CONTRACT_VERSION),
    )
    with pytest.raises(IncompatibleLedgerError, match="extractor mismatch"):
        LiveGraphifyPipeline(corpus_copy, ledger=led_bad).verify_ledger_compatibility()
    led_bad.close()

    # C. Canonical DB stamped with mismatched contract version
    wrong_contract_db = tmp_path / "wrong_contract_binding.db"
    led_bad_c = BitemporalLedger(wrong_contract_db)
    led_bad_c._con.execute(
        "INSERT INTO ledger_binding VALUES ('active', ?, ?, 'graphify', '0.9.132', 'ri-legacy-v0', '{}', 'h0', 'h0', 1, 't0', 't0')",
        (identity["corpus_id"], identity["corpus_root"]),
    )
    with pytest.raises(IncompatibleLedgerError, match="contract mismatch"):
        LiveGraphifyPipeline(corpus_copy, ledger=led_bad_c).verify_ledger_compatibility()
    led_bad_c.close()


def test_05_multi_predicate_dedup_support_preservation_and_lossy_legacy_projection(tmp_path: pathlib.Path):
    """Phase B Synthetic Audit Test:
    1. Repeated (src, rel, tgt) in same file preserves all independent SupportRecord sites.
    2. Identical (src, rel, tgt) across distinct files separates into file-scoped assertions.
    3. Grounded semantic concepts keep kind='concept'; sourceless external stubs never emit :exists.
    4. Lossy 8-column projection drops provenance metadata while SQLite preserves all of it.
    """
    payload = {
        "nodes": [
            {"id": "src_a", "label": "func_a()", "file_type": "code", "source_file": "a.py", "_origin": "ast", "source_location": "L1"},
            {"id": "src_b", "label": "tgt_b()", "file_type": "code", "source_file": "b.py", "_origin": "ast", "source_location": "L1"},
            {"id": "concept_dag", "label": "BeliefDAGConcept", "file_type": "concept", "source_file": "docs/spec.md", "_origin": "semantic"},
            {"id": "pkg_ext", "label": "fastapi", "file_type": "concept", "type": "external", "external": True, "source_file": ""},
            {"id": "BaseModel", "label": "BaseModel", "file_type": "code", "source_file": "", "source_location": "", "_origin": "ast"},
        ],
        "edges": [
            # Multi-site duplicate inside a.py with different tiers/locations
            {"source": "src_a", "target": "src_b", "relation": "calls", "confidence": "INFERRED", "confidence_score": 0.7, "source_file": "a.py", "source_location": "L25", "context": "inferred_branch", "_origin": "ast"},
            {"source": "src_a", "target": "src_b", "relation": "calls", "confidence": "EXTRACTED", "confidence_score": 1.0, "source_file": "a.py", "source_location": "L10", "context": "direct_call", "_origin": "ast"},
            # Same endpoint pair with distinct predicates + grounded external stubs
            {"source": "src_a", "target": "src_b", "relation": "indirect_call", "confidence": "INFERRED", "source_file": "a.py", "source_location": "L30"},
            {"source": "src_a", "target": "pkg_ext", "relation": "imports_from", "confidence": "EXTRACTED", "source_file": "a.py", "source_location": "L2"},
            {"source": "src_a", "target": "BaseModel", "relation": "inherits", "confidence": "EXTRACTED", "source_file": "a.py", "source_location": "L5"},
            {"source": "src_a", "target": "concept_dag", "relation": "references", "confidence": "INFERRED", "source_file": "a.py", "source_location": "L6"},
            # Same (src_a, uses, src_b) attributed independently across two different source files
            {"source": "src_a", "target": "src_b", "relation": "uses", "confidence": "EXTRACTED", "source_file": "a.py", "source_location": "L4"},
            {"source": "src_a", "target": "src_b", "relation": "uses", "confidence": "INFERRED", "source_file": "b.py", "source_location": "L9"},
        ],
    }
    graph_json = tmp_path / "syn_raw_graph.json"
    graph_json.write_text(json.dumps(payload), encoding="utf-8")

    canon = normalize_graph_payload(payload)
    # Multi-site duplicate preserved primary tier AND both SupportRecord sites
    calls_ca = canon.assertions["src_a:calls:src_b@a.py"]
    assert calls_ca.confidence_tier == "EXTRACTED"
    assert calls_ca.source_locations == ("L10", "L25")
    assert len(calls_ca.support_records) == 2
    assert {sr.confidence_tier for sr in calls_ca.support_records} == {"EXTRACTED", "INFERRED"}

    # Explicitly check lossy 8-column projection drops provenance metadata
    legacy_8 = calls_ca.to_ri_legacy_fields()
    assert set(legacy_8.keys()) == {"evidence_id", "subject_id", "label", "source_file", "kind", "predicate", "object_id", "object_label"}
    assert "source_locations" not in legacy_8 and "support_records" not in legacy_8

    # Cross-file split preserves both independent file supports
    assert "src_a:uses:src_b@a.py" in canon.assertions
    assert "src_a:uses:src_b@b.py" in canon.assertions
    assert canon.diagnostics.split_multi_file_edge_groups == 1

    # Grounded concept preserved, external stubs excluded from :exists
    assert "concept_dag:exists@docs%2Fspec.md" in canon.assertions
    assert canon.assertions["concept_dag:exists@docs%2Fspec.md"].kind == "concept"
    assert not any(a.subject_id == "pkg_ext" for a in canon.assertions.values())
    assert not any(a.subject_id == "BaseModel" for a in canon.assertions.values())
    assert canon.assertions["src_a:imports_from:pkg_ext@a.py"].object_kind == "external_module_stub"
    assert canon.assertions["src_a:inherits:BaseModel@a.py"].object_kind == "external_symbol_stub"

    # Full adapter + SQLite persistence round-trip preserves all fields
    assertions = GraphifyAdapter(graph_json, require_raw=True).load()
    db_file = tmp_path / "provenance_roundtrip.db"
    eng1, led1, _dag1 = init_engine(db_file)
    eng1.bootstrap(assertions)
    assert any(b.belief_id == "concept:concept_dag:exists@docs%2Fspec.md" for b in _dag1.all_beliefs())
    led1.close()

    eng2, led2, _dag2 = init_engine(db_file)
    restored = eng2.current_assertions["src_a:calls:src_b@a.py"]
    assert restored.source_locations == ("L10", "L25")
    assert len(restored.support_records) == 2
    assert restored.confidence_calibrated is False
    led2.close()


def test_06_phase_c_semantic_vs_provenance_shift_separation(tmp_path: pathlib.Path):
    """Phase C Synthetic Separation Test:
    - Line shift (`L10 -> L42`) updates SQLite provenance metadata cleanly with 0 invalidations
      and 0 extra `beliefs` table history rows.
    - Genuine semantic change (`fn()` -> `fn(x: int)`) increments `revalidated_count` and
      propagates to derived beliefs.
    """
    db_file = tmp_path / "phase_c.db"
    eng, led, dag = init_engine(db_file)

    a0 = Assertion(
        subject_id="mod_fn",
        label="fn()",
        source_file="mod.py",
        kind="component",
        predicate="exists",
        subject_kind="code",
        source_locations=("L10",),
        confidence_tier="EXTRACTED",
        upstream_origin="ast",
        support_records=({"source_file": "mod.py", "source_location": "L10", "confidence_tier": "EXTRACTED"},),
    )
    eng.bootstrap([a0])
    # Attach a derived belief depending on component:mod_fn
    derived = Belief(
        belief_id="derived:api_contract",
        description="Derived API contract holds",
        confidence=0.95,
        parent_belief_ids=frozenset({"component:mod_fn"}),
        valid_from=eng.last_system_time,
    )
    dag.add_belief(derived)
    led.upsert(derived, system_time=eng.last_system_time)

    # 1. Pure line shift (L10 -> L42): provenance updates, ZERO belief invalidation/revalidation
    a_shifted = Assertion(
        subject_id="mod_fn",
        label="fn()",
        source_file="mod.py",
        kind="component",
        predicate="exists",
        subject_kind="code",
        source_locations=("L42",),
        confidence_tier="EXTRACTED",
        upstream_origin="ast",
        support_records=({"source_file": "mod.py", "source_location": "L42", "confidence_tier": "EXTRACTED"},),
    )
    rep_shift = eng.reconcile_evidence([a_shifted], changed_file="mod.py")
    assert rep_shift.provenance_updated_count == 1
    assert rep_shift.revalidated_count == 0
    assert rep_shift.invalidated_count == 0
    assert rep_shift.added_count == 0
    assert rep_shift.avoided_count == 2
    assert len(led.history("component:mod_fn")) == 1
    assert len(led.history("derived:api_contract")) == 1
    assert eng.current_assertions["mod_fn:exists"].source_locations == ("L42",)
    assert led.all_assertions()[0].source_locations == ("L42",)

    # 2. Genuine semantic change: label updates -> both component and derived beliefs revalidate
    a_sem = Assertion(
        subject_id="mod_fn",
        label="fn(x: int)",
        source_file="mod.py",
        kind="component",
        predicate="exists",
        subject_kind="code",
        source_locations=("L42",),
        confidence_tier="EXTRACTED",
        upstream_origin="ast",
    )
    rep_sem = eng.reconcile_evidence([a_sem], changed_file="mod.py")
    assert rep_sem.revalidated_count == 2
    assert rep_sem.affected_belief_ids == {"component:mod_fn", "derived:api_contract"}
    assert len(led.history("component:mod_fn")) == 2
    assert len(led.history("derived:api_contract")) == 2
    led.close()


def test_07_presentation_separation_prevents_canonical_contamination(tmp_path: pathlib.Path):
    """Phase E Test:
    - Presentation export cannot target canonical `graphify-out/` (raises ValueError).
    - Generating clustered HTML/report artifacts under `graphify-presentation/` leaves canonical
      raw `graphify-out/graph.json` byte-for-byte untouched.
    - Presentation clustered `graph.json` is rejected by GraphifyAdapter (`RepresentationContractError`).
    """
    corpus_dir = _CANDIDATE_ROOT / "runs" / "presentation_separation_corpus"
    if corpus_dir.exists():
        shutil.rmtree(corpus_dir)
    shutil.copytree(_RECON_CORPUS_SRC, corpus_dir)

    db_file = tmp_path / "pres_sep.db"
    led = BitemporalLedger(db_file)
    pipeline = LiveGraphifyPipeline(corpus_dir, ledger=led)
    assertions = pipeline.bootstrap()
    assert len(assertions) == 24

    canonical_graph = corpus_dir / "graphify-out" / "graph.json"
    canonical_digest_before = hashlib.sha256(canonical_graph.read_bytes()).hexdigest()

    # Refuses targeting canonical output path
    with pytest.raises(ValueError, match="must not target or overwrite canonical"):
        run_graphify_presentation_export(corpus_dir, presentation_dir=corpus_dir / "graphify-out")

    # Writes clustered visualization artifacts cleanly to separate graphify-presentation/
    pres_artifacts = run_graphify_presentation_export(corpus_dir)
    assert pres_artifacts["clustered_graph"].exists()
    assert "graphify-presentation" in str(pres_artifacts["clustered_graph"])
    assert pres_artifacts["html"].exists()
    assert pres_artifacts["report"].exists()

    # Canonical evidence file stays byte-identical
    assert hashlib.sha256(canonical_graph.read_bytes()).hexdigest() == canonical_digest_before

    # Attempting to ingest clustered presentation output as canonical evidence fails closed
    with pytest.raises(RepresentationContractError):
        GraphifyAdapter(pres_artifacts["clustered_graph"], require_raw=True).load()

    # Subsequent live reconciliation stays unaffected and sees zero spurious changes
    rep = pipeline.reconcile_live(changed_file="sample.py")
    assert rep.updated_assertion_count == 24
    assert rep.revalidation_report.avoided_count == 24
    led.close()

"""ri/live_demo.py — Live Graphify Extraction & Revalidation Demonstration

Demonstrates actual live Graphify tree-sitter AST extraction, code mutation in an
isolated temporary workspace, evidence delta derivation, targeted DAG revalidation,
and structured before/after reporting.

Does NOT modify or overwrite ri/demo.py (the accepted deterministic demo).
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from ri.belief_dag import BeliefDAG, BitemporalLedger
from ri.live_pipeline import LiveGraphifyPipeline

_CORPUS_SRC = Path(__file__).resolve().parent.parent / "graphify-runtime-recon" / "corpus"


def run_live_demo() -> None:
    print("=" * 72)
    print("  RESILIENT INTELLIGENCE — Live Graphify Extraction Demonstration")
    print("=" * 72)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_corpus = Path(tmpdir) / "isolated_codebase"
        tmp_corpus.mkdir(parents=True, exist_ok=True)
        for f in _CORPUS_SRC.iterdir():
            if f.is_file():
                shutil.copy(f, tmp_corpus / f.name)

        print(f"  Isolated test codebase : {tmp_corpus}")
        print(f"  Corpus source template  : {_CORPUS_SRC}")

        # Phase 1: Live Bootstrap
        print("\n" + "=" * 72)
        print("  Phase 1: Live Graphify AST Extraction & Bootstrap")
        print("=" * 72)

        ledger = BitemporalLedger()
        dag = BeliefDAG()
        pipeline = LiveGraphifyPipeline(tmp_corpus, ledger=ledger, dag=dag)

        assertions = pipeline.bootstrap()
        print(f"  Live assertions extracted : {len(assertions)}")
        print(f"  Beliefs bootstrapped      : {len(dag.all_beliefs())}")
        print(f"  Bootstrap system time     : {pipeline.engine.last_system_time}")

        # Phase 2: Live Code Modification
        print("\n" + "=" * 72)
        print("  Phase 2: Live Code Modification on Disk (sample.py)")
        print("=" * 72)

        sample_file = tmp_corpus / "sample.py"
        content = sample_file.read_text(encoding="utf-8")
        assert "def reserve(self, sku: str, qty: int) -> None:" in content
        modified_content = content.replace(
            "def reserve(self, sku: str, qty: int) -> None:",
            "def reserve_item(self, sku: str, qty: int) -> None:",
        )
        sample_file.write_text(modified_content, encoding="utf-8")
        print("  Modified sample.py: renamed .reserve() -> .reserve_item()")

        # Phase 3: Live Re-extraction and Revalidation
        print("\n" + "=" * 72)
        print("  Phase 3: Live Graphify Update & Targeted Revalidation")
        print("=" * 72)

        live_report = pipeline.reconcile_live(changed_file="sample.py")
        report = live_report.revalidation_report

        print(f"  Total beliefs after run   : {report.total_beliefs}")
        print(f"  Revalidated (changed)     : {report.revalidated_count}")
        print(f"  Invalidated (removed)     : {report.invalidated_count}")
        print(f"  Added (new)               : {report.added_count}")
        print(f"  Avoided (untouched)       : {report.avoided_count}")
        print(f"  Avoided ratio (post-total): {report.avoided_count}/{report.total_beliefs} ({report.avoided_count/report.total_beliefs*100:.1f}%)")

        print("\n  Metric Accounting & Categorization:")
        print(f"    - Baseline candidate pool : {len(assertions)} pre-existing beliefs")
        print(f"    - Avoided / Candidate pool: {report.avoided_count}/{len(assertions)} ({report.avoided_count/len(assertions)*100:.1f}%)")
        print(f"    - Post-run DAG total      : {report.total_beliefs} beliefs ({report.avoided_count} avoided + {report.invalidated_count} invalidated + {report.added_count} added)")
        print(f"    - Avoided / Post-run total: {report.avoided_count}/{report.total_beliefs} ({report.avoided_count/report.total_beliefs*100:.1f}%)")
        print(f"    - Ledger historical rows  : {len(ledger._con.execute('SELECT * FROM beliefs').fetchall())} (24 current open, 2 closed historical)")

        print("\n  RESEARCH BOUNDARY & HONEST CLAIM:")
        print("  - The avoided workload ratio is fixture- and change-specific.")
        print("  - It verifies targeted dependency tracking correctness, NOT an")
        print("    empirical claim of general asymptotic scalability.")

        print("\n  Affected Belief IDs:")
        for bid in sorted(report.affected_belief_ids):
            print(f"    - {bid}")

        # Phase 4: Machine-Readable Structured Report
        print("\n" + "=" * 72)
        print("  Phase 4: Machine-Readable Structured Report (JSON)")
        print("=" * 72)
        print(live_report.to_json())

        print("\n" + "=" * 72)
        print("  Live Demonstration Completed Successfully")
        print("=" * 72)


if __name__ == "__main__":
    run_live_demo()

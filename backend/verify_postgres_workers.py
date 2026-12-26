"""Run the cross-process PostgreSQL parity check inside the dedicated cluster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

BASE = Path(__file__).resolve().parent
PYTHON = BASE / ".venv" / "Scripts" / "python.exe"
URL = "postgresql://ri_test@127.0.0.1:55471/ri_product_parity"
sys.path[:0] = [str(BASE), str(BASE / ".venv/Lib/site-packages")]

from psycopg import connect, sql
from ri.belief_dag import LedgerBinding
from ri.postgres_ledger import PostgresLedger


def run_worker(name, count):
    with closing(PostgresLedger(URL, schema=name)) as ledger:
        stamps = [ledger.update_snapshot_lineage(uuid4().hex).snapshot_sequence for _ in range(count)]
    print(json.dumps({"pid": os.getpid(), "committed_sequences": stamps}))


def main():
    schema = "parity_workers_" + uuid4().hex
    with connect(URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            with closing(PostgresLedger(URL, schema=schema)) as ledger:
                ledger.set_binding(LedgerBinding("cross_process", "sample", "graphify", "0.9.129",
                                                 "ri-canonical-v3", {}, "start", "start"))
            argv = [str(PYTHON), "-I", "-S", "-B", str(__file__), schema, "8"]
            start = time.perf_counter()
            def worker():
                return subprocess.run(argv, cwd=BASE, capture_output=True, check=True, text=True, timeout=30)
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(worker) for _ in range(2)]
                results = [job.result() for job in jobs]
            traces = [json.loads(result.stdout) for result in results]
            committed = sorted(seq for trace in traces for seq in trace["committed_sequences"])
            with closing(PostgresLedger(URL, schema=schema)) as ledger:
                end = ledger.get_binding().snapshot_sequence
            assert len({trace["pid"] for trace in traces}) == 2
            assert committed == list(range(2, 18)) and end == 17
            evidence = {"status": "PASS", "worker_results": traces, "final_sequence": end,
                        "argv": argv, "seconds": round(time.perf_counter() - start, 4),
                        "exit_codes": [res.returncode for res in results]}
            (BASE / "reports/postgres-workers.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
            print(json.dumps(evidence))
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1].startswith("parity_workers_"):
        run_worker(sys.argv[1], int(sys.argv[2]))
    else:
        main()

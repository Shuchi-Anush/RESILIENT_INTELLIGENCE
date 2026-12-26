"""Durable measurements, independent SQLite accounting and stale-source controls."""
from contextlib import closing
from datetime import datetime
import sqlite3

from tests.test_project_workspace import _fixture, _client, _project, _ok, _wait, _operation


def _snapshot(api, project):
    return _ok(api.get(project + "/v1/research"))


def _current_counts(db):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as reader:
        def counts(sql):
            return dict(reader.execute(sql).fetchall())
        return {
            "assertions": reader.execute("SELECT COUNT(*) FROM assertions").fetchone()[0],
            "base": counts("SELECT status, COUNT(*) FROM beliefs WHERE system_to IS NULL "
                           "AND belief_id NOT IN (SELECT belief_id FROM derived_beliefs) GROUP BY status"),
            "derived": counts("SELECT status, COUNT(*) FROM beliefs WHERE system_to IS NULL "
                              "AND belief_id IN (SELECT belief_id FROM derived_beliefs) GROUP BY status"),
            "prior": reader.execute("SELECT COUNT(*) FROM beliefs WHERE system_to IS NOT NULL").fetchone()[0],
            "outcomes": counts("SELECT research_state,COUNT(*) FROM derived_beliefs GROUP BY research_state"),
        }


def test_receipt_survives_restart_and_distinguishes_latest_source(tmp_path, monkeypatch):
    origin = _fixture(tmp_path, monkeypatch) / "repo"
    origin.mkdir()
    source = origin / "service.py"
    original = b"def first():\n    return 1\n\ndef second():\n    return 2\n\ndef caller():\n    return first() + second()\n"
    source.write_bytes(original)
    with _client() as api:
        project = _project(api, origin)
        assert api.get(project+"/v1/research").status_code == 409
        _wait(api, project, _operation(api, project, "index"))
        first = _snapshot(api, project)
        assert first["receipt"] is None and first["receipt_status"] == "unavailable"
        assert not first["session_telemetry_available"]
        assertions = _ok(api.get(project + "/workspace/api/assertions"))
        providers = [a["evidence_id"] for a in assertions if a["predicate"]=="exists"
                     and a["subject_id"].endswith(("_first","_second"))]
        assert len(providers) == 2
        _ok(api.post(project+"/workspace/api/derived/register", json={
            "belief_id":"derived:test:alternative", "rule_id":"R2_ALTERNATIVE_SUPPORT", "evidence_ids":providers,
        }))
        source.write_bytes(original.replace(b"first", b"renamed"))
        _wait(api, project, _operation(api, project, "refresh"))
        changed = _snapshot(api, project)
        assert changed["receipt"]["source_changed"]
        derived = _ok(api.get(project+"/workspace/api/derived/derived%3Atest%3Aalternative"))
        assert derived["research_state"] == "SUPPORTED_VALID" and len(derived["active_supports"]) == 1
        assert changed["receipt_status"] == "current" and changed["session_telemetry_available"]
        assert changed["receipt"]["comparison"]["full_comparator_executed"]
        assert datetime.fromisoformat(changed["receipt"]["recorded_at"]).utcoffset().total_seconds() == 0

        source.write_bytes(original)
        old = _snapshot(api, project)
        assert old["freshness"] == "changed" and old["receipt_status"] == "historical"
        _wait(api, project, _operation(api, project, "refresh"))
        derived = _ok(api.get(project+"/workspace/api/derived/derived%3Atest%3Aalternative"))
        assert len(derived["active_supports"]) == 2
        _wait(api, project, _operation(api, project, "refresh"))
        final = _snapshot(api, project)
        cmp = final["receipt"]["comparison"]
        assert final["receipt_status"] == "current" and not final["receipt"]["source_changed"]
        assert cmp["full_comparator_executed"] and cmp["targeted_vs_full_parity"]
        assert cmp["targeted_existing_evaluations"] == cmp["changed_existing"] == cmp["invalidated_existing"] == 0
        assert cmp["full_existing_evaluations"] == cmp["eligible_existing"] == cmp["reference_unaffected_existing"]
        assert cmp["avoided_existing_evaluations"] == cmp["full_existing_evaluations"]
        db = tmp_path / "registry" / project.split("/")[-1] / "ledger.db"
        independent = _current_counts(db)
        stored = final["accounting"]
        assert stored["assertions"] == independent["assertions"]
        assert stored["latest_base_by_status"] == independent["base"]
        assert stored["latest_derived_by_status"] == independent["derived"]
        assert stored["prior_system_revisions"] == independent["prior"]
        assert stored["derived_outcomes"] == independent["outcomes"]
        assert stored["latest_system_beliefs"] == sum(independent["base"].values())+sum(independent["derived"].values())

    with _client() as api:
        reopened = _snapshot(api, project)
        assert reopened["receipt"] == final["receipt"] and reopened["accounting"] == final["accounting"]
        assert reopened["receipt_status"] == "current" and not reopened["session_telemetry_available"]
        pin = {k: final["snapshot"][k] for k in ("snapshot_sequence","snapshot_hash")}
        ctx = _ok(api.post(project+"/v1/context", json=dict(pin,kind="research")))
        assert ctx["data"]["receipt"] == final["receipt"]
        assert api.post(project+"/v1/context", json=dict(pin,kind="research") |
                        {"snapshot_sequence":pin["snapshot_sequence"]-1}).status_code == 409
        _ok(api.post(project+"/workspace/api/derived/register", json={
            "belief_id":"derived:test:extra", "rule_id":"R2_ALTERNATIVE_SUPPORT", "evidence_ids":providers,
        }))
        assert _snapshot(api, project)["receipt_status"] == "historical"


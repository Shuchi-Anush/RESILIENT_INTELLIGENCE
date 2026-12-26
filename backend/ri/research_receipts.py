"""Read back measured project reconciliations without promoting stale telemetry."""
from datetime import datetime, timezone
from hashlib import sha256
import json


def _binding(binding):
    return {
        "corpus_id": binding.corpus_id,
        "snapshot_hash": binding.last_snapshot_hash,
        "snapshot_sequence": binding.snapshot_sequence,
        "graphify_version": binding.extractor_version,
    }


def _state_digest(state):
    specs = [{"belief_id": spec.belief_id, "rule_id": spec.rule_id, "params": spec.params,
              "evidence_ids": sorted(spec.evidence_ids), "parent_belief_ids": sorted(spec.parent_belief_ids)}
             for spec in state.registry.all_specs()]
    rows = state.ledger.load_derived_states()
    payload = [sorted(specs, key=lambda x: x["belief_id"]), sorted(rows, key=lambda x: x["belief_id"])]
    return sha256(json.dumps(payload, sort_keys=True, default=sorted, allow_nan=False).encode("utf8")).hexdigest()


def capture(state, operation_id, prior_binding, reconciliation):
    """Called with the project operation lock after a successful refresh/presentation."""
    binding = state.ledger.get_binding()
    comparison = reconciliation["derived"]
    metrics = comparison["metrics"]
    did_compare = metrics["full_comparator_executed"]
    source_changed = prior_binding[1] != binding.last_snapshot_hash
    candidates = metrics["selected_existing_count"]
    eligible = metrics["eligible_existing_count"]
    reference_affected = metrics["reference_affected_count"] if did_compare else None
    return {
        "receipt_version": 1,
        "operation_id": operation_id,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": _binding(binding),
        "previous_snapshot": {"snapshot_sequence": prior_binding[0], "snapshot_hash": prior_binding[1]},
        "derived_state_sha256": _state_digest(state),
        "source_changed": source_changed,
        "base_reconciliation": comparison["base"],
        "comparison": {
            "full_comparator_executed": did_compare,
            "eligible_existing": eligible,
            "selected_existing_candidates": candidates,
            "targeted_existing_evaluations": metrics["evals_existing_targeted"],
            "full_existing_evaluations": metrics["evals_existing_full"] if did_compare else None,
            "reference_affected_existing": reference_affected,
            "reference_unaffected_existing": eligible - reference_affected if did_compare else None,
            "changed_existing": metrics["changed_outcome_count"],
            "invalidated_existing": comparison["derived"]["newly_invalidated_count"],
            "added_derived": metrics["newly_derived_count"],
            "avoided_existing_evaluations": eligible - metrics["evals_existing_targeted"] if did_compare else None,
            "avoided_existing_pct": metrics["avoided_existing_pct"] if did_compare else None,
            "targeted_vs_full_parity": metrics["targeted_vs_full_parity"] if did_compare else None,
            "timings_ms": metrics["timings_ms"],
        },
    }


def readback(store, project_id, state, freshness):
    """Return the newest successfully recorded comparison and mark its applicability."""
    with store.lock:
        row = store.db.execute(
            "SELECT json_extract(result, '$.comparator_receipt') AS receipt FROM operations "
            "WHERE project_id=? AND kind='refresh' AND state='succeeded' "
            "AND json_type(result, '$.comparator_receipt')='object' "
            "ORDER BY updated_at DESC, id DESC LIMIT 1", (project_id,)
        ).fetchone()
    receipt = json.loads(row["receipt"]) if row else None
    current = bool(receipt and freshness == "current" and
                   receipt["snapshot"] == _binding(state.ledger.get_binding()) and
                   receipt["derived_state_sha256"] == _state_digest(state))
    accounting = state.ledger.belief_accounting()
    accounting["registered_rule_specs"] = len(state.registry.all_specs())
    return {
        "accounting": accounting,
        "receipt_status": "current" if current else "historical" if receipt else "unavailable",
        "receipt": receipt,
        "session_telemetry_available": bool(receipt and receipt["operation_id"] ==
                                            getattr(state, "last_research_operation", None)),
    }


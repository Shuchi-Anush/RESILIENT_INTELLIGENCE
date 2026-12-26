"""Freshness and staged native incremental qualification on isolated corpora."""
import hashlib

from fastapi.testclient import TestClient

from ri.app import create_app
from ri.live_pipeline import compute_corpus_identity
from ri.projection_cache import ProjectionCache


def test_language_override_participates_in_snapshot_identity(tmp_path):
    root = tmp_path/"c"
    root.mkdir()
    (root/"custom.widget").write_text("def widget():\n    return 3\n", encoding="utf8")
    config = root/".graphifyrc"
    config.write_text("language.widget=python\n", encoding="utf8")
    old = compute_corpus_identity(root)
    config.write_text("language.widget=typescript\n", encoding="utf8")
    new = compute_corpus_identity(root)
    assert old["code_files"] == new["code_files"] == ["custom.widget"]
    assert old["snapshot_hash"] != new["snapshot_hash"]


def test_incremental_preview_checks_forced_parity_without_committing(tmp_path):
    root=tmp_path/"c"
    root.mkdir()
    core=root/"core.py"
    core.write_text("def compute():\n    return 42\n",encoding="utf8")
    caller=root/"entry.py"
    caller.write_text("from core import compute\n\ndef run():\n    return compute()\n",encoding="utf8")
    app=create_app(tmp_path/"ledger.db",root,projection_cache=ProjectionCache())
    with TestClient(app) as client:
        response=client.post("/api/bootstrap",json={})
        assert response.status_code==200,response.text
        assertions=client.get("/api/assertions").json()
        beliefs=client.get("/api/beliefs").json()
        binding=app.state.ledger.get_binding()
        graph=root/"graphify-out/graph.json"
        published=graph.read_bytes()
        manifest=graph.with_name("manifest.json")
        raw_manifest=manifest.read_bytes()

        manifest.write_text("{",encoding="utf8")
        try:
            broken=client.post("/api/graphify/incremental-preview")
            assert broken.status_code in (409,502) and app.state.ledger.get_binding()==binding
            assert graph.read_bytes()==published and client.get("/api/assertions").json()==assertions
        finally:
            manifest.write_bytes(raw_manifest)

        core.write_text("def replacement():\n    return 42\n",encoding="utf8")
        caller.write_text(caller.read_text(encoding="utf8").replace("compute","replacement"),encoding="utf8")
        preview=client.post("/api/graphify/incremental-preview")
        assert preview.status_code==200,preview.text
        result=preview.json()
        assert result["equivalent"] and result["phase"]=="verified_preview"
        assert result["base_snapshot_hash"]==binding.last_snapshot_hash
        assert result["candidate_snapshot_hash"]!=result["base_snapshot_hash"]
        assert result["raw_graph_sha256"] and result["normalized_graph_sha256"] and result["forced_graph_sha256"]
        assert graph.read_bytes()==published and manifest.read_bytes()==raw_manifest
        assert app.state.ledger.get_binding()==binding
        assert client.get("/api/assertions").json()==assertions and client.get("/api/beliefs").json()==beliefs
        assert client.post("/api/graphify/query",json={"operation":"def","name":"replacement"}).status_code==409

        update=client.post("/api/reconcile",json={"codebase_path":str(root)})
        assert update.status_code==200,update.text
        assert update.json()["invalidated_count"]>0
        assert app.state.ledger.get_binding().last_snapshot_hash==result["candidate_snapshot_hash"]
        assert hashlib.sha256(graph.read_bytes()).hexdigest()==result["forced_graph_sha256"]

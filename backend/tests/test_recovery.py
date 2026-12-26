from dataclasses import replace
from unittest.mock import Mock, patch

import pytest
from ri.adapter import Assertion
from ri.config import init_engine
from ri.project_store import _rename_stage
from ri.guidance import Context


def test_rename_transient_only(tmp_path):
    src = Mock()
    transient = PermissionError()
    transient.winerror = 5
    src.rename.side_effect = [transient, None]
    with patch("ri.project_store.time.sleep"):
        _rename_stage(src, tmp_path / "new")
        assert src.rename.call_count == 2
        src.rename.side_effect = transient
        with pytest.raises(PermissionError):
            _rename_stage(src, tmp_path / "new")
        assert src.rename.call_count == 7
        with pytest.raises(PermissionError):
            _rename_stage(src, tmp_path)
        assert src.rename.call_count == 8


def test_context_arity_and_confinement():
    ref = dict(snapshot_hash="a"*64, snapshot_sequence=1)
    for bad in ({"kind":"evidence"}, {"kind":"summary", "evidence_id":"x"},
                {"kind":"query","query":{"operation":"section","file":"../secret.md","name":"key"}},
                {"kind":"query","query":{"operation":"def","name":"--help"}},
                {"kind":"summary","unexpected":True}):
        with pytest.raises(ValueError):
            Context(**ref, **bad)


def test_import_context_only(tmp_path):
    def edge(context):
        return Assertion("py_from_pkg", "from_pkg.py", "py/from_pkg.py", "dependency",
                         "imports_from", "py_pkg_engine", "engine.py",
                         context=context, source_locations=("L1",),
                         support_records=({"source_file":"py/from_pkg.py", "source_location":"L1",
                                           "context":context},)).as_bound_assertion()
    old, new = edge("submodule_import"), edge("import")
    assert old.semantic_key() == new.semantic_key() and old.provenance_key() != new.provenance_key()
    db = tmp_path / "context.db"
    engine, ledger, dag = init_engine(db)
    try:
        engine.bootstrap([old])
        before = {b.belief_id: b.system_from for b in dag.all_beliefs()}
        report = engine.reconcile_evidence([new], changed_file=old.source_file)
        assert report.provenance_updated_count == 1
        assert report.revalidated_count == report.invalidated_count == 0
        assert before and before == {b.belief_id: b.system_from for b in dag.all_beliefs()}
    finally:
        ledger.close()
    engine, ledger, dag = init_engine(db)
    try:
        assert engine.current_assertions[new.evidence_id].context == "import"
        assert all(len(ledger.history(k)) == 1 for k in before)
    finally:
        ledger.close()


@pytest.mark.parametrize("kind", ["offline-html", "wiki"])
def test_managed_download_does_not_lock_snapshot_swap(tmp_path, kind):
    from types import SimpleNamespace
    from ri.graphify_product import _export_path, ExportFormat

    project = tmp_path / "0123456789ab"
    source = project / "c"
    source.mkdir(parents=True)
    (project / "ledger.db").touch()
    identity = SimpleNamespace(snapshot_sequence=1, graph_sha256="b"*64)
    snapshot = SimpleNamespace(root=source, identity=identity)
    path = _export_path(snapshot, ExportFormat(kind))
    assert path.parent == project / "exports" / ("1-" + "b"*16)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"version one")
    with path.open("rb") as stream:
        source.rename(project / "previous")
        source.mkdir()
        identity.snapshot_sequence += 1
        assert _export_path(snapshot, ExportFormat(kind)) != path
        assert stream.read() == b"version one"

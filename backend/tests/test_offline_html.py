"""Tests for RI-OFFLINE-001 / RI-OFFLINE-001B self-contained native Graphify HTML offline bundling.

Includes explicitly labeled adversarial security test fixtures verifying script-termination,
HTML-comment breakout, vendored-tag spoofing, external-attribute, and JS network-API rejection.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil

from fastapi.testclient import TestClient
from graphify.exporters.html import to_html
import networkx as nx
import pytest

from ri.app import create_app
from ri.graphify_product import ExportFormat
from ri.offline_html import (
    VIS_NETWORK_CDN_URL,
    VIS_NETWORK_SHA256,
    VIS_NETWORK_SRI384,
    VIS_NETWORK_VERSION,
    audit_html_external_resources,
    inline_native_graph_html,
    load_verified_vis_network_bundle,
)
from ri.projection_cache import ProjectionCache

_PINNED_TAG = (
    f'<script src="{VIS_NETWORK_CDN_URL}"\n'
    f'        integrity="{VIS_NETWORK_SRI384}"\n'
    f'        crossorigin="anonymous"></script>'
)


def _extract_js_array(html_text: str, name: str) -> str:
    match = re.search(rf"const {re.escape(name)} = (\[.*?\]);\s*\n", html_text, re.DOTALL)
    assert match is not None, f"Missing JS constant {name}"
    return match.group(1)


def test_vendored_vis_network_bundle_integrity():
    inline_js, meta = load_verified_vis_network_bundle()
    assert meta["package"] == "vis-network"
    assert meta["version"] == VIS_NETWORK_VERSION
    assert meta["license"] == "(Apache-2.0 OR MIT)"
    assert meta["sha384_sri"] == VIS_NETWORK_SRI384
    assert meta["sha256"] == VIS_NETWORK_SHA256
    assert meta["sourcemap_trailer_stripped"] is True
    assert "sourceMappingURL=" not in inline_js
    assert "</script" not in inline_js.lower()
    assert "vis=" in inline_js or "vis-network" in inline_js


def test_tampered_bundle_is_rejected(tmp_path):
    bad = tmp_path / "vis-network.min.js"
    bad.write_text("console.log('tampered');\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-384 mismatch"):
        load_verified_vis_network_bundle(bad)


def test_inline_rejects_unpinned_duplicate_and_external_leaks():
    unpinned = (
        "<!DOCTYPE html><html><head>"
        '<script src="https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>'
        "</head><body></body></html>"
    )
    with pytest.raises(ValueError, match="unpinned or unexpected"):
        inline_native_graph_html(
            unpinned,
            corpus_id="c1",
            snapshot_hash="a" * 64,
            snapshot_sequence=1,
            graph_sha256="b" * 64,
        )

    dup = f"<html><head>{_PINNED_TAG}{_PINNED_TAG}</head><body></body></html>"
    with pytest.raises(ValueError, match="at most 1"):
        inline_native_graph_html(
            dup,
            corpus_id="c1",
            snapshot_hash="a" * 64,
            snapshot_sequence=1,
            graph_sha256="b" * 64,
        )

    leaked = (
        f'<html><head>{_PINNED_TAG}<link rel="stylesheet" href="https://cdn.example/a.css"></head>'
        '<body><div id="sidebar"><div id="stats">1 nodes</div></div></body></html>'
    )
    with pytest.raises(ValueError, match="external resource"):
        inline_native_graph_html(
            leaked,
            corpus_id="c1",
            snapshot_hash="a" * 64,
            snapshot_sequence=1,
            graph_sha256="b" * 64,
        )


def test_security_fixture_adversarial_audit_vectors():
    """Security test fixture: verify fail-closed detection of bypass attempts."""
    # Fake data-ri-vendored tag spoof must NOT hide fetch()
    spoof = '<script data-ri-vendored="vis-network@9.1.6">fetch("https://evil.example")</script>'
    spoof_violations = audit_html_external_resources(f"<html><head></head><body>{spoof}</body></html>")
    assert "unverified-vendored-script-tag" in spoof_violations
    assert "script-network-api" in spoof_violations

    # Unquoted attributes, srcset, meta refresh, dynamic import, importScripts
    assert "https://evil.example/a.png" in audit_html_external_resources(
        "<html><head></head><body><img src=https://evil.example/a.png></body></html>"
    )
    assert "https://evil.example/b.png" in audit_html_external_resources(
        '<html><head></head><body><img srcset="https://evil.example/b.png 2x"></body></html>'
    )
    assert "https://evil.example/r" in audit_html_external_resources(
        '<html><head><meta http-equiv="refresh" content="0;url=https://evil.example/r"></head><body></body></html>'
    )
    assert "https://evil.example/font.woff2" in audit_html_external_resources(
        "<html><head><style>@import url('https://evil.example/font.woff2');</style></head><body></body></html>"
    )
    assert "script-network-api" in audit_html_external_resources(
        "<html><head></head><body><script>import('https://evil.example/m.js')</script></body></html>"
    )
    assert "script-network-api" in audit_html_external_resources(
        "<html><head></head><body><script>importScripts('https://evil.example/w.js')</script></body></html>"
    )


def test_security_fixture_hostile_metadata_and_graph_labels(tmp_path):
    """Security test fixture: comment breakout, script termination, HTML injection, determinism."""
    graph = nx.Graph()
    hostile_label = '</script><script>alert(1)</script><!-- <img src=x onerror=alert(1)> "quote"'
    hostile_file = 'dir/evil--> <script>fetch("https://evil.example")</script>.py'
    graph.add_node("n1", label=hostile_label, source_file=hostile_file, file_type="code")
    graph.add_node("n2", label="normal_node", source_file="safe.py", file_type="code")
    graph.add_edge("n1", "n2", relation="calls", confidence="EXTRACTED", _src="n1", _tgt="n2")

    raw_path = tmp_path / "graph.html"
    assert to_html(graph, {0: ["n1", "n2"]}, str(raw_path), community_labels={0: "<b>comm</b>"})
    raw_html = raw_path.read_text(encoding="utf-8")

    # Also test adversarial provenance metadata containing comment breakout tokens
    out1, meta1 = inline_native_graph_html(
        raw_html,
        corpus_id="c1--><script>alert(9)</script><!--",
        snapshot_hash="a" * 64,
        snapshot_sequence=1,
        graph_sha256="b" * 64,
        representation="clustered-->bad",
        graphify_version="0.9.129--><x>",
    )
    out2, _ = inline_native_graph_html(
        raw_html,
        corpus_id="c1--><script>alert(9)</script><!--",
        snapshot_hash="a" * 64,
        snapshot_sequence=1,
        graph_sha256="b" * 64,
        representation="clustered-->bad",
        graphify_version="0.9.129--><x>",
    )
    # Deterministic byte-identical output
    assert out1 == out2
    assert hashlib.sha256(out1.encode("utf-8")).hexdigest() == hashlib.sha256(out2.encode("utf-8")).hexdigest()

    # No script-termination breakout or unescaped hostile HTML comment breakout
    assert "<script>alert(1)</script>" not in out1
    assert "<script>alert(9)</script>" not in out1
    assert "<img src=x onerror=alert(1)>" not in out1
    assert "<b>comm</b>" not in out1
    assert "clustered-->bad" not in out1
    assert "0.9.129--><x>" not in out1
    assert meta1["renderer"] == "native-vis-network-offline"
    # Post-hoc standalone audit verifies the inlined vendored block cryptographically
    assert audit_html_external_resources(out1) == []

    # Tampering a single byte inside the vendored script block fails post-hoc audit
    tampered = out1.replace("/* Inlined offline", "/* Xnlined offline", 1)
    assert "unverified-vendored-script-tag" in audit_html_external_resources(tampered)
    banner_changed = out1.replace("((Apache-2.0 OR MIT))", "((changed label))", 1)
    assert banner_changed != out1
    assert "tampered-vendored-script-block" in audit_html_external_resources(banner_changed)

    # Ensure LF-normalized output and also verify raw literal '<' inside RAW_NODES is rejected
    bad_data = out1.replace(r"\u003cscript>fetch", "<script>fetch", 1)
    assert "unsafe-embedded-data-array" in audit_html_external_resources(bad_data)

    # Also test a legitimate function named fetch() does not cause false positives inside valid JSON
    assert "script-network-api" not in audit_html_external_resources(out1)

    # Multiple </head> tags rejected fail-closed
    multi_head = f"<html><head>{_PINNED_TAG}</head><head></head><body></body></html>"
    with pytest.raises(ValueError, match="exactly 1 </head>"):
        inline_native_graph_html(
            multi_head,
            corpus_id="c1",
            snapshot_hash="a" * 64,
            snapshot_sequence=1,
            graph_sha256="b" * 64,
        )


def test_large_canvas_passthrough_without_cdn_tag():
    canvas_html = (
        "<!DOCTYPE html><html><head><title>Large</title></head>"
        '<body><canvas id="c"></canvas><div id="stats">5001 nodes</div></body></html>'
    )
    out, meta = inline_native_graph_html(
        canvas_html,
        corpus_id="big",
        snapshot_hash="c" * 64,
        snapshot_sequence=2,
        graph_sha256="d" * 64,
    )
    assert meta["renderer"] == "native-canvas-large-offline"
    assert '<meta name="ri-graph-provenance"' in out
    assert 'id="ri-provenance"' in out
    assert audit_html_external_resources(out) == []


@pytest.fixture(scope="module")
def real_corpus_product(tmp_path_factory):
    work = tmp_path_factory.mktemp("off")
    root = work / "c"
    root.mkdir()
    ri_dir = Path(__file__).resolve().parent.parent / "ri"
    for src in sorted(ri_dir.glob("*.py")):
        if src.name == "offline_html.py":
            continue
        shutil.copy2(src, root / src.name)
    app = create_app(work / "ledger.db", root, projection_cache=ProjectionCache())
    with TestClient(app) as client:
        boot = client.post("/api/bootstrap", json={"valid_time": "2026-12-23T00:00:00Z"})
        assert boot.status_code == 200, boot.text
        pres = client.post("/api/presentation", json={})
        assert pres.status_code == 200, pres.text
        yield client, root


def test_offline_html_export_on_real_corpus_preserves_data_and_ledger(real_corpus_product):
    client, root = real_corpus_product
    raw_graph_path = root / "graphify-out" / "graph.json"
    raw_graph_before = raw_graph_path.read_bytes()
    raw_html_path = root / "graphify-presentation" / "graphify-out" / "graph.html"
    raw_html = raw_html_path.read_text(encoding="utf-8")
    assert VIS_NETWORK_CDN_URL in raw_html  # upstream presentation stays unmodified

    before = {route: client.get(route).json() for route in ("/api/assertions", "/api/beliefs", "/api/derived")}
    arch = client.get("/api/graphify/architecture").json()
    assert arch["nodes"] >= 20 and arch["edges"] >= 20 and len(arch["communities"]) >= 2

    export_resp = client.post(f"/api/graphify/exports/{ExportFormat.NATIVE_OFFLINE_HTML.value}")
    assert export_resp.status_code == 200, export_resp.text
    receipt = export_resp.json()
    assert receipt["format"] == "offline-html"
    assert receipt["filename"] == "graph-offline.html"
    assert receipt["external_browser_assets"] is False
    assert receipt["snapshot"] == arch["snapshot"]

    dl = client.get(receipt["url"])
    assert dl.status_code == 200, dl.text
    assert dl.headers["content-disposition"].startswith("attachment")
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert hashlib.sha256(dl.content).hexdigest() == receipt["sha256"]
    assert len(dl.content) == receipt["bytes"]

    offline_html = dl.content.decode("utf-8")
    assert audit_html_external_resources(offline_html) == []
    assert VIS_NETWORK_CDN_URL not in offline_html
    assert 'data-ri-vendored="vis-network@9.1.6"' in offline_html
    assert f'data-ri-integrity="{VIS_NETWORK_SRI384}"' in offline_html
    assert "sourceMappingURL=" not in offline_html
    assert '<meta name="ri-graph-provenance"' in offline_html
    assert 'id="ri-provenance"' in offline_html
    assert "clustered presentation" in offline_html

    # Exact parity on Graphify's generated RAW_NODES / RAW_EDGES / LEGEND arrays
    for const_name in ("RAW_NODES", "RAW_EDGES", "LEGEND"):
        assert _extract_js_array(offline_html, const_name) == _extract_js_array(raw_html, const_name)

    # Missing raw graph.html returns 409 presentation_missing rather than 502
    stale = raw_html_path.with_name(".graph.html.stale")
    stale.write_text("test stale presentation", encoding="utf-8")
    try:
        stale_response = client.post(f"/api/graphify/exports/{ExportFormat.NATIVE_OFFLINE_HTML.value}")
        assert stale_response.status_code == 409
        assert stale_response.json()["detail"]["code"] == "presentation_missing"
    finally:
        stale.unlink()
    saved_html = raw_html_path.read_bytes()
    try:
        raw_html_path.unlink()
        missing_resp = client.post(f"/api/graphify/exports/{ExportFormat.NATIVE_OFFLINE_HTML.value}")
        assert missing_resp.status_code == 409
        assert missing_resp.json()["detail"]["code"] == "presentation_missing"
    finally:
        raw_html_path.write_bytes(saved_html)

    # Confirm offline-canvas export remains operational
    canvas_resp = client.post("/api/graphify/exports/offline-canvas")
    assert canvas_resp.status_code == 200, canvas_resp.text
    canvas_dl = client.get(canvas_resp.json()["url"])
    assert canvas_dl.status_code == 200
    assert b"Canvas renderer" in canvas_dl.content

    # Confirm raw graph and authoritative RI ledger are untouched
    assert raw_graph_path.read_bytes() == raw_graph_before
    assert all(client.get(route).json() == value for route, value in before.items())

    # Confirm staleness guard returns 409 when source changes
    sample = next(root.glob("*.py"))
    original = sample.read_bytes()
    try:
        sample.write_text(original.decode("utf-8") + "\n# mutated\n", encoding="utf-8")
        assert client.get("/api/graphify/exports/offline-html").status_code == 409
    finally:
        sample.write_bytes(original)
    assert client.get("/api/graphify/exports/offline-html").status_code == 200

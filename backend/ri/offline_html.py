"""Offline self-contained bundler for unmodified Graphify native HTML exports.

Inlines the exact pinned vis-network@9.1.6 standalone UMD bundle verified
against Graphify's Subresource Integrity SHA-384 pin without modifying
vendor/graphify/ or fetching assets dynamically at runtime.
"""
from __future__ import annotations

import base64
import hashlib
import html as _html
import json
from pathlib import Path
import re
import stat
from typing import Any

VIS_NETWORK_VERSION = "9.1.6"
VIS_NETWORK_CDN_URL = (
    "https://unpkg.com/vis-network@9.1.6/standalone/umd/vis-network.min.js"
)
VIS_NETWORK_SRI384 = (
    "sha384-Ux6phic9PEHJ38YtrijhkzyJ8yQlH8i/+buBR8s3mAZOJrP1gwyvAcIYl3GWtpX1"
)
VIS_NETWORK_SHA256 = (
    "576bb887733eb01bb52ee75b90ef46d818454de5fddb5b616fb8a298d307ca12"
)
VIS_NETWORK_ASSET_DIR = Path(__file__).resolve().parent / "assets" / "vis-network" / VIS_NETWORK_VERSION
VIS_NETWORK_BUNDLE_PATH = VIS_NETWORK_ASSET_DIR / "vis-network.min.js"
_MAX_BUNDLE_BYTES = 2 * 1024 * 1024

_PINNED_SCRIPT_RE = re.compile(
    r'<script\s+src="https://unpkg\.com/vis-network@9\.1\.6/standalone/umd/vis-network\.min\.js"\s+'
    r'integrity="sha384-Ux6phic9PEHJ38YtrijhkzyJ8yQlH8i/\+buBR8s3mAZOJrP1gwyvAcIYl3GWtpX1"\s+'
    r'crossorigin="anonymous">\s*</script>',
    re.DOTALL,
)
_SOURCE_MAP_TRAILER_RE = re.compile(r"(?:\r?\n)?//# sourceMappingURL=vis-network\.min\.js\.map\s*$")
_EXTERNAL_ATTR_RE = re.compile(
    r"""<(?:script|link|img|image|iframe|object|embed|source|video|audio|form|base)\b[^>]*?\b"""
    r"""(?:src|href|xlink:href|data|poster|action|formaction|codebase)\s*=\s*"""
    r"""(?:["']([^"']+)["']|([^\s"'=<>`]+))""",
    re.IGNORECASE | re.DOTALL,
)
_SRCSET_ATTR_RE = re.compile(
    r"""\bsrcset\s*=\s*(?:["']([^"']+)["']|([^\s"'<>`]+))""",
    re.IGNORECASE,
)
_META_REFRESH_RE = re.compile(
    r"""<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*url\s*=\s*([^"'>\s]+)""",
    re.IGNORECASE | re.DOTALL,
)
_CSS_EXT_RE = re.compile(
    r"""(?:@import\s+(?:url\()?["']?|url\(\s*["']?|image-set\(\s*["']?)((?:https?:)?//[^"')\s,]+)""",
    re.IGNORECASE,
)
_ANY_SCRIPT_OPEN_RE = re.compile(r"<script\b", re.IGNORECASE)
_ANY_SCRIPT_CLOSE_RE = re.compile(r"</script", re.IGNORECASE)
_UNSAFE_HTML_COMMENT_RE = re.compile(r"<!--|-->")
_SCRIPT_SPAN_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_VENDORED_TAG_RE = re.compile(
    r'<script\s+data-ri-vendored="vis-network@9\.1\.6"\s+'
    r'data-ri-integrity="sha384-Ux6phic9PEHJ38YtrijhkzyJ8yQlH8i/\+buBR8s3mAZOJrP1gwyvAcIYl3GWtpX1">\r?\n'
    r"/\* Inlined offline from npm vis-network@9\.1\.6 \(.*?\); sha384=.*?; trailing sourceMappingURL stripped for offline use\. \*/\r?\n"
    r"(.*?)\r?\n</script>",
    re.DOTALL,
)
_DATA_ARRAY_PREFIX_RE = re.compile(
    r"const\s+(?:RAW_NODES|RAW_EDGES|LEGEND|HYPEREDGES)\s*=\s*"
)
_JS_NETWORK_RE = re.compile(
    r"\b(?:fetch\s*\(|XMLHttpRequest\b|WebSocket\b|EventSource\b|sendBeacon\s*\(|importScripts\s*\(|import\s*\()"
)
_SAFE_COMMENT_TOKEN_RE = re.compile(r"[^A-Za-z0-9._:@/-]")
_PROVENANCE_BANNER_PREFIX = "/* Inlined offline from npm vis-network@9.1.6"


def _is_external_ref(ref: str) -> bool:
    stripped = ref.strip()
    return stripped.startswith("//") or bool(re.match(r"^https?://", stripped, re.IGNORECASE))


def _safe_comment_token(value: str, max_len: int = 96) -> str:
    """Sanitize provenance fields for safe inclusion inside an HTML comment."""
    cleaned = _SAFE_COMMENT_TOKEN_RE.sub("_", value)
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned[:max_len]


def _build_inline_script_tag(inline_js: str, bundle_meta: dict[str, Any]) -> str:
    return (
        f'<script data-ri-vendored="vis-network@{VIS_NETWORK_VERSION}" '
        f'data-ri-integrity="{VIS_NETWORK_SRI384}">\n'
        f"{_PROVENANCE_BANNER_PREFIX} ({bundle_meta['license']}); "
        f"sha384={bundle_meta['sha384_sri']}; trailing sourceMappingURL stripped for offline use. */\n"
        f"{inline_js}\n"
        "</script>"
    )


def load_verified_vis_network_bundle(bundle_path: Path | None = None) -> tuple[str, dict[str, Any]]:
    """Read and cryptographically verify the vendored vis-network@9.1.6 JS bundle."""
    target = bundle_path or VIS_NETWORK_BUNDLE_PATH
    info = target.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        or info.st_nlink != 1
        or info.st_size > _MAX_BUNDLE_BYTES
    ):
        raise ValueError("Vendored vis-network bundle must be a bounded regular local file")
    raw = target.read_bytes()
    sri384 = "sha384-" + base64.b64encode(hashlib.sha384(raw).digest()).decode("ascii")
    sha256_hex = hashlib.sha256(raw).hexdigest()
    if sri384 != VIS_NETWORK_SRI384:
        raise ValueError(f"vis-network SHA-384 mismatch: expected {VIS_NETWORK_SRI384}, got {sri384}")
    if sha256_hex != VIS_NETWORK_SHA256:
        raise ValueError(f"vis-network SHA-256 mismatch: expected {VIS_NETWORK_SHA256}, got {sha256_hex}")

    text = raw.decode("utf-8")
    # Remove only the trailing sourcemap pointer so offline DevTools does not attempt a 404 fetch.
    inline_js = _SOURCE_MAP_TRAILER_RE.sub("", text)
    if _ANY_SCRIPT_OPEN_RE.search(inline_js) or _ANY_SCRIPT_CLOSE_RE.search(inline_js):
        raise ValueError("Vendored vis-network bundle contains an unsafe script tag token")
    if _UNSAFE_HTML_COMMENT_RE.search(inline_js):
        raise ValueError("Vendored vis-network bundle contains an unsafe HTML comment token")
    if _JS_NETWORK_RE.search(inline_js):
        raise ValueError("Vendored vis-network bundle contains an unexpected network API call")

    meta = {
        "package": "vis-network",
        "version": VIS_NETWORK_VERSION,
        "license": "(Apache-2.0 OR MIT)",
        "sha384_sri": sri384,
        "sha256": sha256_hex,
        "bytes": len(raw),
        "sourcemap_trailer_stripped": inline_js != text,
    }
    return inline_js, meta


def _strip_verified_vendor_block(
    html_text: str,
    *,
    allowed_inline_block: str | None = None,
    bundle_path: Path | None = None,
) -> tuple[str, list[str]]:
    """Remove only an exact verified vendored vis-network script block; fail closed on tampering."""
    if allowed_inline_block is not None:
        count = html_text.count(allowed_inline_block)
        if count == 1:
            return html_text.replace(allowed_inline_block, "", 1), []
        if count > 1:
            return html_text, ["duplicate-vendored-script-block"]
        return html_text, ["missing-expected-vendored-script-block"]

    # Verify the entire tag, including the banner surrounding the pinned bundle.
    matches = list(_VENDORED_TAG_RE.finditer(html_text))
    if not matches:
        if 'data-ri-vendored="vis-network@9.1.6"' in html_text:
            return html_text, ["unverified-vendored-script-tag"]
        return html_text, []
    if len(matches) > 1:
        return html_text, ["duplicate-vendored-script-block"]
    try:
        expected_js, metadata = load_verified_vis_network_bundle(bundle_path)
    except (OSError, ValueError):
        return html_text, ["vendored-bundle-unavailable"]
    expected = _build_inline_script_tag(expected_js, metadata)
    if matches[0].group(0).replace("\r\n", "\n") != expected.replace("\r\n", "\n"):
        return html_text, ["tampered-vendored-script-block"]
    return html_text[: matches[0].start()] + html_text[matches[0].end() :], []


def _strip_validated_json_arrays(script_body: str) -> tuple[str, bool]:
    """Strip Graphify's inert JSON data arrays using json.JSONDecoder only when valid JSON with zero literal '<'."""
    decoder = json.JSONDecoder()
    parts: list[str] = []
    pos = 0
    valid = True
    while True:
        match = _DATA_ARRAY_PREFIX_RE.search(script_body, pos)
        if match is None:
            parts.append(script_body[pos:])
            break
        parts.append(script_body[pos : match.end()])
        try:
            _, end_idx = decoder.raw_decode(script_body, match.end())
        except json.JSONDecodeError:
            valid = False
            parts.append(script_body[match.end() :])
            break
        raw_json = script_body[match.end() : end_idx]
        if "<" in raw_json or not isinstance(decoder.decode(raw_json), list):
            valid = False
            parts.append(raw_json)
        else:
            parts.append("[]")
        pos = end_idx
    return "".join(parts), valid


def audit_html_external_resources(
    html_text: str,
    *,
    allowed_inline_block: str | None = None,
    bundle_path: Path | None = None,
) -> list[str]:
    """Return any external resource references, unverified vendored tags, or JS network APIs."""
    violations: list[str] = []
    without_vendor, vendor_errors = _strip_verified_vendor_block(
        html_text, allowed_inline_block=allowed_inline_block, bundle_path=bundle_path
    )
    violations.extend(vendor_errors)

    # Scan non-script markup for external URLs (quoted or unquoted).
    non_script = _SCRIPT_SPAN_RE.sub("", without_vendor)
    for match in _EXTERNAL_ATTR_RE.finditer(non_script):
        url = match.group(1) or match.group(2) or ""
        if _is_external_ref(url):
            violations.append(url)
    for match in _SRCSET_ATTR_RE.finditer(non_script):
        raw_val = match.group(1) or match.group(2) or ""
        for part in raw_val.split(","):
            candidate = part.strip().split()[0] if part.strip() else ""
            if _is_external_ref(candidate):
                violations.append(candidate)
    for match in _META_REFRESH_RE.finditer(non_script):
        url = match.group(1).strip()
        if _is_external_ref(url):
            violations.append(url)
    for match in _CSS_EXT_RE.finditer(non_script):
        url = match.group(1)
        if _is_external_ref(url):
            violations.append(url)
    for script_match in _SCRIPT_SPAN_RE.finditer(without_vendor):
        body = script_match.group(0)
        exec_body, json_ok = _strip_validated_json_arrays(body)
        if not json_ok:
            violations.append("unsafe-embedded-data-array")
        if _JS_NETWORK_RE.search(exec_body):
            violations.append("script-network-api")
        if re.search(r'<script\b[^>]*\bsrc\s*=', body, re.IGNORECASE):
            violations.append("external-script-src")
    return sorted(set(violations))


def _inject_lineage_footer(html_text: str, lineage_note: str) -> str:
    """Append provenance strictly inside the native #stats div (scoped to #sidebar when present)."""
    sidebar_idx = html_text.find('<div id="sidebar">')
    search_start = sidebar_idx if sidebar_idx >= 0 else 0
    stats_re = re.compile(r'(<div id="stats">.*?</div>)', re.DOTALL)
    match = stats_re.search(html_text, pos=search_start)
    if match is None:
        return html_text
    updated = match.group(1).removesuffix("</div>") + lineage_note + "</div>"
    return html_text[: match.start()] + updated + html_text[match.end() :]


def inline_native_graph_html(
    raw_html: str,
    *,
    corpus_id: str,
    snapshot_hash: str,
    snapshot_sequence: int,
    graph_sha256: str,
    representation: str = "clustered",
    graphify_version: str = "0.9.133",
    bundle_path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """Transform unmodified Graphify graph.html into a verified offline self-contained HTML artifact."""
    head_close_count = len(re.findall(r"</head>", raw_html, re.IGNORECASE))
    if head_close_count != 1:
        raise ValueError(f"graph.html must contain exactly 1 </head> tag, found {head_close_count}")

    matches = list(_PINNED_SCRIPT_RE.finditer(raw_html))
    provenance: dict[str, Any] = {
        "corpus_id": corpus_id,
        "snapshot_hash": snapshot_hash,
        "snapshot_sequence": snapshot_sequence,
        "graph_sha256": graph_sha256,
        "representation": representation,
        "graphify_version": graphify_version,
        "offline_mode": "self_contained",
    }

    allowed_inline_block: str | None = None
    if len(matches) == 1:
        inline_js, bundle_meta = load_verified_vis_network_bundle(bundle_path)
        provenance.update(
            {
                "renderer": "native-vis-network-offline",
                "vis_network_version": bundle_meta["version"],
                "vis_network_license": bundle_meta["license"],
                "bundle_sha384": bundle_meta["sha384_sri"],
                "bundle_sha256": bundle_meta["sha256"],
                "sourcemap_trailer_stripped": bundle_meta["sourcemap_trailer_stripped"],
            }
        )
        # Enhance the pinned template only, before inlining the untouched SRI-verified library.
        tail = raw_html[matches[0].end():]
        tail = tail.replace('<input id="search"', '<input aria-label="Search graph nodes" id="search"', 1)
        tail = tail.replace('<div id="graph">', '<div id="graph" role="main" aria-label="Code graph">', 1)
        tail = tail.replace('<div id="sidebar">', '<div id="sidebar" role="complementary">', 1)
        tail = tail.replace("cb.className = 'legend-cb';",
                            "cb.className = 'legend-cb'; cb.setAttribute('aria-label','Toggle '+c.label);", 1)
        tail = tail.replace("</head>", "<style>#info-content,.field,#sidebar{overflow-wrap:anywhere}"
                            ":root{--muted:#b8bed0;--count:#b8bed0;--focus:#9bcaff}"
                            ':root[data-theme="light"]{--muted:#495466;--count:#495466;--focus:#154b9a}'
                            ":focus-visible{outline:3px solid var(--focus);outline-offset:2px}</style></head>", 1)
        tail = tail.replace("<body>", '<body><header style="position:absolute;clip-path:inset(50%)"><h1>Code graph</h1></header>', 1)
        for heading in ("Node Info", "Communities"):
            tail = tail.replace(f"<h3>{heading}</h3>", f"<h2>{heading}</h2>", 1)
        for panel in ("#info-panel", "#legend-wrap"):
            tail = tail.replace(panel + " h3 {", panel + " h2 {", 1)
        script_tag = _build_inline_script_tag(inline_js, bundle_meta)
        allowed_inline_block = script_tag
        out = raw_html[: matches[0].start()] + script_tag + tail
    elif len(matches) == 0:
        # Graphify's html_large Canvas 2D fallback (>5,000 nodes) emits no CDN tag.
        if re.search(r"vis-network|unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com", raw_html, re.IGNORECASE):
            raise ValueError("graph.html references an unpinned or unexpected external visualization script")
        provenance["renderer"] = "native-canvas-large-offline"
        out = raw_html
    else:
        raise ValueError(f"Expected at most 1 pinned vis-network script tag, found {len(matches)}")

    meta_json = _html.escape(json.dumps(provenance, sort_keys=True, ensure_ascii=True), quote=True)
    meta_tag = f'<meta name="ri-graph-provenance" content="{meta_json}">\n'
    safe_ver = _safe_comment_token(graphify_version, 32)
    safe_corpus = _safe_comment_token(corpus_id, 96)
    safe_rep = _safe_comment_token(representation, 32)
    safe_sha = _safe_comment_token(graph_sha256[:16], 16)
    comment_text = (
        f"<!-- RI-OFFLINE-001B: self-contained Graphify {safe_ver} {provenance['renderer']}; "
        f"corpus={safe_corpus}; snapshot=s{snapshot_sequence}; graph_sha256={safe_sha}; "
        f"{safe_rep} presentation (distinct from raw graph and authoritative RI ledger) -->\n"
    )
    head_idx = out.lower().rfind("</head>")
    body_idx = out.lower().find("<body")
    if head_idx < 0 or (body_idx >= 0 and head_idx > body_idx):
        raise ValueError("graph.html has an invalid </head> position")
    out = out[:head_idx] + comment_text + meta_tag + out[head_idx:]

    renderer_label = (
        "vis-network " + VIS_NETWORK_VERSION
        if provenance["renderer"] == "native-vis-network-offline"
        else "Canvas 2D"
    )
    lineage_note = (
        f'<div id="ri-provenance" style="font-size:10px;color:var(--count);margin-top:4px;overflow-wrap:anywhere;">'
        f"Snapshot s{snapshot_sequence} &middot; {_html.escape(representation)} presentation "
        f'&middot; graph <span style="white-space:nowrap">{_html.escape(graph_sha256[:12])}</span> '
        f"&middot; offline {renderer_label}"
        f"</div>"
    )
    out = _inject_lineage_footer(out, lineage_note)

    violations = audit_html_external_resources(
        out, allowed_inline_block=allowed_inline_block, bundle_path=bundle_path
    )
    if violations:
        raise ValueError(f"Offline HTML audit blocked external resource(s): {', '.join(violations)}")
    return out, provenance

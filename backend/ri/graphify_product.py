"""Constrained local reads and native exports for the bound Code Graph snapshot."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from importlib.util import find_spec
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any, Literal
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ri.belief_dag import LedgerBinding
from ri.config import local_workspace_path
from ri.live_pipeline import (
    EXPECTED_GRAPHIFY_VERSION, GraphifyExecutionError, _default_env, _load_complete_snapshot,
    compute_corpus_identity, discover_corpus, resolve_graphify_runtime,
)

_GRAPH_BYTES = 16 * 1024 * 1024
_MAX_NODES = 20_000
_MAX_LINKS = 100_000
_MAX_EXPORT_NODES = 5_000
_MAX_EXPORT_BYTES = 64 * 1024 * 1024
_TEXT_LIMIT = 96_000


class GraphifyProductError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class Operation(StrEnum):
    QUERY = "query"
    EXPLAIN = "explain"
    PATH = "path"
    AFFECTED = "affected"
    DEFINITION = "def"
    CALLERS = "callers"
    CALLEES = "callees"
    CHAIN = "chain"
    IMPORTERS = "importers"
    TESTS = "tests"
    OUTLINE = "outline"
    GOD_NODES = "god-nodes"
    CYCLES = "cycles"
    SECTION = "section"


class ExportFormat(StrEnum):
    TREE = "tree"
    CALLFLOW = "callflow-html"
    WIKI = "wiki"
    OBSIDIAN = "obsidian"
    GRAPHML = "graphml"
    CANVAS = "offline-canvas"
    NATIVE_OFFLINE_HTML = "offline-html"
    CYPHER = "cypher"
    SVG = "svg"


_EXPORT_NAMES = {
    ExportFormat.TREE: "GRAPH_TREE.html", ExportFormat.CALLFLOW: "callflow.zip",
    ExportFormat.WIKI: "wiki.zip", ExportFormat.OBSIDIAN: "obsidian.zip",
    ExportFormat.GRAPHML: "graph.graphml", ExportFormat.CANVAS: "offline-canvas.html",
    ExportFormat.NATIVE_OFFLINE_HTML: "graph-offline.html",
    ExportFormat.CYPHER: "cypher.txt", ExportFormat.SVG: "graph.svg",
}
_NEEDS_NAME = set(Operation) - {Operation.GOD_NODES, Operation.CYCLES}
_TWO_NAMES = {Operation.PATH, Operation.CHAIN}


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _regular(path: Path, size_limit: int) -> Path:
    path = local_workspace_path(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > size_limit:
        raise ValueError("Source Analysis input must be a bounded, unlinked local file")
    return path


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    operation: Operation
    name: str | None = Field(default=None, min_length=1, max_length=500)
    target: str | None = Field(default=None, min_length=1, max_length=500)
    file: str | None = Field(default=None, min_length=1, max_length=260)
    depth: int = Field(default=2, ge=1, le=6)
    traversal: Literal["bfs", "dfs"] = "bfs"
    direction: Literal["directed", "undirected"] = "directed"
    limit: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def validate_names(self) -> QueryRequest:
        if (self.name is not None) != (self.operation in _NEEDS_NAME):
            raise ValueError("This operation has a different name arity")
        if (self.target is not None) != (self.operation in _TWO_NAMES):
            raise ValueError("Only path and chain accept a target")
        if self.file is not None:
            path = PureWindowsPath(self.file)
            if (self.operation != Operation.SECTION or path.anchor
                    or ".." in path.parts or ":" in self.file
                    or path.suffix.lower() not in {".md", ".mdx", ".qmd"}):
                raise ValueError("Section file must be a corpus-relative Markdown path")
        for value in (self.name, self.target):
            if value is not None and (value.startswith("-") or any(ord(char) < 32 for char in value)):
                raise ValueError("Names must be single-line graph selectors, not command options")
        return self


class SnapshotIdentity(BaseModel):
    corpus_id: str
    snapshot_hash: str
    snapshot_sequence: int
    graph_sha256: str
    representation: Literal["raw", "clustered"]
    graphify_version: Literal["0.9.133"] = EXPECTED_GRAPHIFY_VERSION


class QueryResult(BaseModel):
    snapshot: SnapshotIdentity
    operation: Operation
    outcome: Literal["ok", "ambiguous", "not_found", "no_path"]
    native_exit_code: int
    text: str
    truncated: bool
    document: DocumentIdentity | None = None


class DocumentIdentity(BaseModel):
    source_file: str
    sha256: str


class ExportCapability(BaseModel):
    format: ExportFormat
    available: bool
    reason: str | None = None


class Capabilities(BaseModel):
    graphify_version: str
    corpus_bound: bool
    operations: list[Operation]
    exports: list[ExportCapability]
    incremental_preview: Literal["verified_against_forced"] = "verified_against_forced"


class Community(BaseModel):
    id: int
    label: str
    hub_label: str
    member_count: int
    cohesion: float


class Architecture(BaseModel):
    snapshot: SnapshotIdentity
    nodes: int
    edges: int
    directed: bool
    node_types: dict[str, int]
    relationships: dict[str, int]
    communities: list[Community]
    members: list[str]
    highly_connected: list[dict[str, Any]]
    surprising_connections: list[dict[str, Any]]


class Artifact(BaseModel):
    snapshot: SnapshotIdentity
    format: ExportFormat
    state: Literal["ready"] = "ready"
    filename: str
    url: str
    sha256: str
    bytes: int
    generated_at: datetime
    external_browser_assets: bool


class TreeSymbol(BaseModel):
    id: str
    source_file: str
    source_location: str


class TreeNodeData(BaseModel):
    name: str
    total_count: int
    children: list[TreeNodeData] = Field(default_factory=list)
    symbol: TreeSymbol | None = None


TreeNodeData.model_rebuild()


class NativeTreeResponse(BaseModel):
    snapshot: SnapshotIdentity
    project_label: str
    total_nodes: int
    total_edges: int
    root: TreeNodeData
    symbol_locations: dict[str, list[dict[str, str]]] = Field(default_factory=dict)


class CallflowDiagramNode(BaseModel):
    id: str
    label: str
    source_file: str = ""
    source_location: str = ""
    kind: str = "function"
    degree: int = 0


class CallflowDiagramEdge(BaseModel):
    source: str
    target: str
    relation: str
    confidence: str = "EXTRACTED"
    weight: float = 1.0


class CallflowRow(BaseModel):
    node_id: str
    label: str
    source_file: str = ""
    source_location: str = ""
    kind: str = "function"
    callers: list[str] = Field(default_factory=list)
    callees: list[str] = Field(default_factory=list)


class CallflowSection(BaseModel):
    id: str
    name: str
    communities: list[str]
    node_count: int
    edge_count: int
    keywords: list[str]
    key_files: list[dict[str, Any]]
    diagram_nodes: list[CallflowDiagramNode]
    diagram_edges: list[CallflowDiagramEdge]
    call_rows: list[CallflowRow]
    mermaid: str


class CallflowOverviewEdge(BaseModel):
    source_section: str
    target_section: str
    count: int
    top_relation: str


class NativeCallflowResponse(BaseModel):
    snapshot: SnapshotIdentity
    project_name: str
    total_nodes: int
    total_edges: int
    community_count: int
    flow_chain: str
    overview_mermaid: str
    overview_edges: list[CallflowOverviewEdge]
    sections: list[CallflowSection]


def capabilities(bound: bool) -> Capabilities:
    svg = all(find_spec(package) is not None for package in ("matplotlib", "PIL"))
    return Capabilities(
        graphify_version=EXPECTED_GRAPHIFY_VERSION, corpus_bound=bound, operations=list(Operation),
        exports=[ExportCapability(format=kind, available=kind != ExportFormat.SVG or svg,
                 reason="Install and qualify the pinned distribution's svg extra" if kind == ExportFormat.SVG
                 and not svg else None) for kind in ExportFormat],
    )


@dataclass(frozen=True)
class GraphSnapshot:
    root: Path
    raw: bytes
    identity: SnapshotIdentity
    node_count: int

    @classmethod
    def load(cls, binding: LedgerBinding | None, *, clustered: bool = False) -> GraphSnapshot:
        if binding is None:
            raise GraphifyProductError(409, "unbound", "Bootstrap a corpus first")
        try:
            runtime = resolve_graphify_runtime()
            if (binding.extractor_provider, binding.extractor_version) != (runtime["provider"], runtime["version"]):
                raise GraphifyProductError(409, "extractor_mismatch",
                                           "This graph is bound to another extractor. Use a fresh project ledger.")
            root = local_workspace_path(binding.corpus_root)
            discovery = compute_corpus_identity(root)
            if discovery["snapshot_hash"] != binding.last_snapshot_hash:
                raise GraphifyProductError(409, "source_changed", "Reconcile source changes first")
            parent = root / "graphify-presentation"
            if clustered:
                marker = _regular(parent / "ri-presentation.json", 128)
                if marker.read_text(encoding="ascii") != binding.last_snapshot_hash:
                    raise GraphifyProductError(409, "presentation_stale", "Regenerate the clustered presentation")
            graph = _regular((parent if clustered else root) / "graphify-out/graph.json", _GRAPH_BYTES)
            raw = graph.read_bytes()
            payload = json.loads(raw)
            nodes, links = payload["nodes"], payload.get("links", payload.get("edges"))
            if not isinstance(nodes, list) or not isinstance(links, list):
                raise ValueError("Code Graph snapshot has no node or relationship array")
            if len(nodes) > _MAX_NODES or len(links) > _MAX_LINKS:
                raise GraphifyProductError(413, "graph_limit", "Code Graph snapshot exceeds the local query limits")
            if not clustered:
                manifest = _regular(graph.with_name("manifest.json"), _GRAPH_BYTES)
                _load_complete_snapshot(root, graph, manifest, discovery)
            _validate_sources(root, payload, set(discovery["code_files"]))
        except FileNotFoundError as exc:
            raise GraphifyProductError(409, "graph_missing", "Generate or reconcile the required graph first") from exc
        except (GraphifyExecutionError, OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            raise GraphifyProductError(409, "graph_unusable", "The selected graph is unsafe, incomplete or invalid") from exc
        return cls(root, raw, SnapshotIdentity(
            corpus_id=binding.corpus_id, snapshot_hash=binding.last_snapshot_hash,
            snapshot_sequence=binding.snapshot_sequence, graph_sha256=hashlib.sha256(raw).hexdigest(),
            representation="clustered" if clustered else "raw",
        ), len(nodes))

    def confirm_source(self) -> None:
        if compute_corpus_identity(self.root)["snapshot_hash"] != self.identity.snapshot_hash:
            raise GraphifyProductError(409, "source_changed", "Source changed during Source Analysis")


def _validate_sources(root: Path, payload: dict, selected: set[str]) -> None:
    """Terse/section can read graph-attributed source, including nested call sites."""
    pending = [payload]
    seen = set()
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            source = value.get("source_file")
            if source:
                if not isinstance(source, str):
                    raise ValueError("Invalid source attribution")
                if source not in seen:
                    path = _regular(root / Path(source), _GRAPH_BYTES)
                    if path.relative_to(root).as_posix() not in selected:
                        raise ValueError("Attribution is outside the committed source selection")
                    seen.add(source)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def _workspace(root: Path) -> Path:
    path = local_workspace_path(root / "graphify-presentation/ri-native")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _native(args: list[str], stage: Path, root: Path, *, worker: bool = False,
            timeout: int = 20, output_dir: Path | None = None) -> subprocess.CompletedProcess:
    env = _default_env(root)
    if output_dir is not None:
        env["GRAPHIFY_OUT"] = str(local_workspace_path(output_dir))
        env["GRAPHIFY_FORCE"] = "0"
    # Terse callers' optional rg scan is broader than RI's committed file set.
    env.update(PATH="", GRAPHIFY_ALLOW_LOCAL_PROVIDERS="0")
    env.pop("RIPGREP_CONFIG_PATH", None)
    invocation = ["-c", _EXPORT_WORKER] if worker else ["-m", "graphify"]
    try:
        return subprocess.run([sys.executable, "-I", "-B", *invocation, *args], cwd=stage,
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf8",
                              errors="replace", timeout=timeout, env=env, check=False)
    except subprocess.TimeoutExpired as exc:
        raise GraphifyProductError(504, "native_timeout", "Source Analysis exceeded the operation deadline") from exc
    except OSError as exc:
        raise GraphifyProductError(502, "native_unavailable", "Could not launch Source Analysis") from exc


def query(snapshot: GraphSnapshot, request: QueryRequest) -> QueryResult:
    if request.file is not None:
        return document_section(snapshot, request.file, request.name or "")
    op = request.operation
    raw, name = snapshot.raw, request.name
    label = None
    if name and name.startswith("tree-node:") and op in {
        Operation.DEFINITION, Operation.CALLERS, Operation.AFFECTED,
    }:
        source_snapshot, _, node_id = name.removeprefix("tree-node:").partition(":")
        if source_snapshot != snapshot.identity.snapshot_hash:
            raise GraphifyProductError(409, "tree_snapshot_changed", "Reload the tree for the current graph")
        payload = json.loads(raw)
        node = next((row for row in payload["nodes"] if row["id"] == node_id), None)
        if node is None or not node.get("source_file"):
            raise GraphifyProductError(404, "tree_node_not_found", "The selected symbol is absent from this graph")
        # Native terse resolution is label-based. Alias only the exact node in
        # the private subprocess input, retaining its identity, arcs and sites.
        label = str(node.get("label") or node_id)
        name = f"ri_exact_{uuid4().hex}"
        node["label"] = name
        raw = json.dumps(payload).encode("utf8")
    args = [op.value]
    args.extend(value for value in (name, request.target) if value is not None)
    if op in {Operation.QUERY, Operation.CALLERS, Operation.AFFECTED}:
        args.extend(["--depth", str(request.depth)])
    if op == Operation.QUERY:
        args.extend(["--budget", "1800"])
        if request.traversal == "dfs":
            args.append("--dfs")
    elif op == Operation.PATH:
        args.append(f"--{request.direction}")
    elif op in {Operation.GOD_NODES, Operation.CYCLES}:
        args.extend(["--top", str(request.limit)])
    elif op == Operation.SECTION:
        args.extend(["--max-chars", "4000"])
    with TemporaryDirectory(dir=_workspace(snapshot.root), prefix="q-") as temporary:
        stage = Path(temporary)
        graph = stage / "graph.json"
        graph.write_bytes(raw)
        (stage / ".graphify_root").write_text(str(snapshot.root), encoding="utf8")
        result = _native([*args, "--graph", str(graph)], stage, snapshot.root)
    text = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    if label is not None and name is not None:
        text = text.replace(name, label)
    if op in _TWO_NAMES and text.lower().startswith(("no path", "no directed path", "no call path")):
        outcome = "no_path"
    elif result.returncode == 0:
        outcome = "ok"
    elif result.returncode in {3, 4}:
        outcome = {3: "ambiguous", 4: "not_found"}[result.returncode]
    else:
        raise GraphifyProductError(502, "native_failed", f"Source Analysis {op.value} failed (exit {result.returncode})")
    snapshot.confirm_source()
    return QueryResult(snapshot=snapshot.identity, operation=op, outcome=outcome, native_exit_code=result.returncode,
                       text=text[:_TEXT_LIMIT], truncated=len(text) > _TEXT_LIMIT)


def document_section(snapshot: GraphSnapshot, relative: str, heading: str) -> QueryResult:
    """Inspect a detected Markdown file with native section logic and its own digest."""
    from networkx import DiGraph
    from graphify.sections import _headings, format_section, read_section, resolve_section_query
    from graphify.serve import _is_ambiguity_refusal

    root = snapshot.root
    source = _regular(root / relative, 1024 * 1024)
    relative = source.relative_to(root).as_posix()
    files = discover_corpus(root)["files"]
    if source not in {root / name for name in files.get("document", ())}:
        raise GraphifyProductError(404, "document_not_found", "Markdown file is outside the selected corpus files")
    raw = source.read_bytes()
    identity = DocumentIdentity(source_file=relative, sha256=hashlib.sha256(raw).hexdigest())
    headings = DiGraph()
    for line, _, title in _headings(raw.decode("utf-8-sig").splitlines()):
        headings.add_node(f"heading:{line}", label=title, source_file=relative, source_location=f"L{line}",
                          file_type="document", node_kind="heading")
    node, refusal = resolve_section_query(headings, heading)
    if node is None:
        ambiguous = _is_ambiguity_refusal(refusal)
        outcome, code, text = ("ambiguous", 3, refusal) if ambiguous else ("not_found", 4, refusal)
    else:
        section, reason = read_section(headings.nodes[node], root, max_chars=4000)
        if section is None:
            raise GraphifyProductError(409, "document_unusable", reason)
        outcome, code, text = "ok", 0, format_section(section, str(headings.nodes[node]["label"]))
    if _digest(source) != identity.sha256:
        raise GraphifyProductError(409, "source_changed", "Markdown changed during section inspection")
    snapshot.confirm_source()
    return QueryResult(snapshot=snapshot.identity, operation=Operation.SECTION, outcome=outcome,
                       native_exit_code=code, document=identity, text=text, truncated=len(text) > _TEXT_LIMIT)


def _resolve_community_labels(graph, communities: dict[int, list[str]], root: Path) -> dict[int, str]:
    from graphify.cluster import label_communities_by_hub

    disk_labels: dict[str, str] = {}
    labels_file = root / "graphify-presentation/graphify-out/.graphify_labels.json"
    if labels_file.is_file() and not labels_file.is_symlink() and labels_file.stat().st_size <= 1_048_576:
        try:
            loaded = json.loads(labels_file.read_text(encoding="utf8"))
            if isinstance(loaded, dict):
                disk_labels = {str(k): str(v).strip() for k, v in loaded.items() if str(v).strip()}
        except (OSError, ValueError):
            disk_labels = {}
    hub_labels = label_communities_by_hub(graph, communities)
    resolved: dict[int, str] = {}
    for cid, members in communities.items():
        override = disk_labels.get(str(cid), "")
        node_name = str(graph.nodes[members[0]].get("community_name") or "").strip() if members else ""
        if override and override != f"Community {cid}":
            resolved[cid] = override
        elif node_name and node_name != f"Community {cid}":
            resolved[cid] = node_name
        else:
            resolved[cid] = hub_labels.get(cid, f"Community {cid}")
    return resolved


def architecture(snapshot: GraphSnapshot, community: int | None) -> Architecture:
    from graphify.analyze import god_nodes, surprising_connections
    from graphify.cluster import label_communities_by_hub, score_all
    from graphify.serve import _communities_from_graph, _read_graph

    with TemporaryDirectory(dir=_workspace(snapshot.root), prefix="a-") as temporary:
        path = Path(temporary) / "graph.json"
        path.write_bytes(snapshot.raw)
        graph = _read_graph(str(path))
    communities = _communities_from_graph(graph)
    if community is not None and community not in communities:
        raise GraphifyProductError(404, "community_not_found", "No matching community in this snapshot")
    cohesion = score_all(graph, communities)
    hub_labels = label_communities_by_hub(graph, communities)
    resolved_labels = _resolve_community_labels(graph, communities, snapshot.root)
    result = Architecture(
        snapshot=snapshot.identity, nodes=graph.number_of_nodes(), edges=graph.number_of_edges(),
        directed=graph.is_directed(), node_types=Counter(str(row.get("file_type", "")) for _, row in graph.nodes(data=True)),
        relationships=Counter(str(row.get("relation", "")) for _, _, row in graph.edges(data=True)),
        communities=[
            Community(
                id=cid,
                label=resolved_labels[cid],
                hub_label=hub_labels[cid],
                member_count=len(members),
                cohesion=cohesion[cid],
            )
            for cid, members in sorted(communities.items())
        ], members=sorted(communities[community]) if community is not None else [],
        highly_connected=god_nodes(graph, top_n=10),
        surprising_connections=surprising_connections(graph, communities, top_n=10),
    )
    snapshot.confirm_source()
    return result


def build_native_tree(snapshot: GraphSnapshot, *, max_children: int = 200) -> NativeTreeResponse:
    """Build native Graphify directory/file/symbol tree JSON without external CDN HTML."""
    from graphify.build import _is_file_node_label
    from graphify.tree_html import build_tree

    payload = json.loads(snapshot.raw)
    nodes = payload.get("nodes") or []
    edges = payload.get("edges", payload.get("links")) or []
    locations: dict[str, list[dict[str, str]]] = {}
    tagged: dict[str, tuple[str, dict[str, str]]] = {}
    for index, row in enumerate(nodes):
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or row.get("id") or "").strip()
        src = str(row.get("source_file") or "").strip()
        loc = str(row.get("source_location") or "").strip()
        if not label or not src:
            continue
        symbol = {"source_file": src, "source_location": loc, "id": str(row.get("id") or label)}
        bucket = locations.setdefault(label, [])
        if len(bucket) < 5:
            bucket.append(symbol)
        if row.get("file_type") != "code" or not _is_file_node_label(label, src):
            # Native leaves retain only labels. Carry the originating node
            # through native grouping and truncation using a private label.
            tag = f"{label}\0{index}"
            row["label"] = tag
            tagged[tag] = label, symbol
    tree_dict = build_tree(payload, project_label=snapshot.root.name or "repository", max_children=max_children)
    pending = [tree_dict]
    while pending:
        branch = pending.pop()
        if branch["name"] in tagged:
            branch["name"], branch["symbol"] = tagged[branch["name"]]
        pending.extend(branch["children"])
    snapshot.confirm_source()
    return NativeTreeResponse(
        snapshot=snapshot.identity,
        project_label=snapshot.root.name or "repository",
        total_nodes=len(nodes),
        total_edges=len(edges),
        root=TreeNodeData.model_validate(tree_dict),
        symbol_locations=locations,
    )


def _directed_presentation_edges(raw: dict) -> list[dict]:
    """Recover explicitly stamped mutual calls for clustered presentation."""
    rows = raw.get("edges", raw.get("links")) or []
    directed = []
    for row in rows:
        if isinstance(row, dict):
            edge = dict(row)
            edge.pop("_ri_reverse_call", None)
            edge["source"] = row.get("_src", row.get("source"))
            edge["target"] = row.get("_tgt", row.get("target"))
            directed.append(edge)
    if raw.get("directed") is not False:
        return directed
    keys = ("source", "target", "relation")
    present = {tuple(row[key] for key in keys) for row in directed
               if all(isinstance(row.get(key), str) for key in keys)}
    for row in list(directed):
        stamp = row.get("reverse_call")
        relation = row.get("relation")
        src, tgt = row.get("target"), row.get("source")
        if not isinstance(stamp, dict) or relation not in {"calls", "indirect_call"}:
            continue
        if not isinstance(src, str) or not isinstance(tgt, str) or not src or not tgt:
            continue
        if src == tgt or (src, tgt, relation) in present:
            continue
        inverse = {key: stamp[key] for key in ("source_file", "source_location", "also_seen") if key in stamp}
        inverse.update(source=src, target=tgt, relation=relation, confidence="UNSPECIFIED",
                       confidence_score=0.0, _ri_reverse_call=True)
        directed.append(inverse)
        present.add((src, tgt, relation))
    return directed


def build_native_callflow(
    snapshot: GraphSnapshot,
    *,
    max_sections: int = 12,
    max_diagram_nodes: int = 18,
    max_diagram_edges: int = 24,
) -> NativeCallflowResponse:
    """Build structured layers and directed call-flow data using Graphify callflow_html."""
    from collections import defaultdict
    from graphify.callflow_html import (
        build_community_index, build_section_node_map, classify_edges,
        derive_sections_from_communities, edge_score, generate_overview_graph,
        generate_section_flowchart, node_display_name, node_kind, normalize_edge,
        normalize_node, normalize_sections, preferred_edges, safe_file_path,
        section_edge_summary, section_keywords, select_diagram_nodes,
    )
    from graphify.serve import _communities_from_graph, _read_graph

    raw = json.loads(snapshot.raw)
    with TemporaryDirectory(dir=_workspace(snapshot.root), prefix="cf-") as temporary:
        path = Path(temporary) / "graph.json"
        path.write_bytes(snapshot.raw)
        nx_graph = _read_graph(str(path))
    groups = _communities_from_graph(nx_graph)
    resolved_labels = {str(cid): lbl for cid, lbl in _resolve_community_labels(nx_graph, groups, snapshot.root).items()}

    raw_nodes = raw.get("nodes") or []
    nodes = [normalize_node(r, i) for i, r in enumerate(raw_nodes) if isinstance(r, dict)]
    edges: list[dict[str, Any]] = []
    for i, edge in enumerate(_directed_presentation_edges(raw)):
        norm = normalize_edge(edge, i)
        if norm is not None:
            edges.append(norm)

    if not nodes:
        snapshot.confirm_source()
        return NativeCallflowResponse(
            snapshot=snapshot.identity, project_name=snapshot.root.name or "repository",
            total_nodes=0, total_edges=0, community_count=0,
            flow_chain="Empty graph", overview_mermaid="", overview_edges=[], sections=[],
        )

    sections = normalize_sections(derive_sections_from_communities(nodes, resolved_labels, "en", max_sections), "en")
    comm_idx = build_community_index(nodes)
    section_nodes_map = build_section_node_map(sections, comm_idx)
    classified = classify_edges(edges, section_nodes_map)
    overview_summary = section_edge_summary(classified)
    overview_edges = [
        CallflowOverviewEdge(
            source_section=src,
            target_section=tgt,
            count=data["count"],
            top_relation=data["relations"].most_common(1)[0][0] if data["relations"] else "relates",
        )
        for (src, tgt), data in sorted(overview_summary.items(), key=lambda item: (-item[1]["count"], item[0]))[:18]
    ]
    overview_mermaid = generate_overview_graph(sections, section_nodes_map, classified, resolved_labels, "en", 1.0)
    # The upstream overview connects disconnected sections by display order.
    # Keep all sections visible, but report only observed production call pairs.
    from graphify.paths import _is_test_path

    def production_node(node):
        path = str(node.get("source_file") or "").replace(chr(92), "/")
        parts = path.lower().split("/")
        return (path and not _is_test_path(path)
                and not {"fixtures", "fixture", "__fixtures__"}.intersection(parts)
                and not parts[-1].endswith((".toml", ".yaml", ".yml", ".ini", ".json", ".cfg")))

    production = {node["id"]: safe_file_path(node["source_file"]) for node in nodes if production_node(node)}
    call_pairs = Counter()
    for edge in classified["inter"]:
        caller = production.get(edge.get("source"))
        callee = production.get(edge.get("target"))
        if caller and callee and caller != callee and edge.get("relation") == "calls":
            call_pairs[caller, callee] += 1
    flow_chain = " · ".join(f"{src} → {tgt}" for (src, tgt), count in call_pairs.most_common(12))
    if not flow_chain:
        flow_chain = "No cross-section production calls identified"

    # Whole-graph caller/callee indices preserving Graphify's global visibility invariant
    node_by_id = {n["id"]: n for n in nodes}
    all_callers: dict[str, set[str]] = defaultdict(set)
    all_callees: dict[str, set[str]] = defaultdict(set)
    degree: Counter[str] = Counter()
    for e in edges:
        src, tgt = e.get("source", ""), e.get("target", "")
        degree[src] += 1
        degree[tgt] += 1
        if e.get("relation") in ("calls", "imports", "imports_from", "uses", "method", "indirect_call"):
            all_callers[tgt].add(src)
            all_callees[src].add(tgt)

    out_sections: list[CallflowSection] = []
    for sec in sections:
        sid = sec["id"]
        if sid == "overview":
            continue
        sec_nodes = section_nodes_map.get(sid, [])
        sec_edges = classified.get("intra", {}).get(sid, [])
        file_counts: Counter[str] = Counter(safe_file_path(n.get("source_file", "")) for n in sec_nodes if n.get("source_file"))
        key_files = [{"path": p, "nodes": c} for p, c in file_counts.most_common(8) if p]

        selected = select_diagram_nodes(sec_nodes, sec_edges, max_diagram_nodes)
        selected_ids = {n["id"] for n in selected}
        visible = [
            e for e in preferred_edges(sec_edges, allow_structure=False)
            if e.get("source") in selected_ids and e.get("target") in selected_ids
        ]
        if not visible:
            visible = [
                e for e in preferred_edges(sec_edges, allow_structure=True)
                if e.get("source") in selected_ids and e.get("target") in selected_ids
            ]
        # The native Mermaid helper filters unknown confidence. A reverse-call
        # stamp is explicit direction evidence, so keep it in RI's structured
        # diagram without assigning a confidence that the stamp does not carry.
        visible.extend(e for e in sec_edges if e.get("_ri_reverse_call")
                       and e.get("source") in selected_ids and e.get("target") in selected_ids
                       and e not in visible)
        visible = sorted(visible, key=edge_score, reverse=True)[:max_diagram_edges]

        diagram_nodes = [
            CallflowDiagramNode(
                id=n["id"],
                label=node_display_name(n, n["id"]),
                source_file=safe_file_path(n.get("source_file", "")),
                source_location=str(n.get("source_location") or ""),
                kind=node_kind(n),
                degree=degree[n["id"]],
            )
            for n in selected
        ]
        diagram_edges = [
            CallflowDiagramEdge(
                source=str(e["source"]),
                target=str(e["target"]),
                relation=str(e.get("relation") or "relates"),
                confidence=str(e.get("confidence") or "EXTRACTED"),
                weight=float(e.get("confidence_score", 1.0)),
            )
            for e in visible
        ]
        call_rows = [
            CallflowRow(
                node_id=n["id"],
                label=str(n.get("label") or n["id"]),
                source_file=safe_file_path(n.get("source_file", "")),
                source_location=str(n.get("source_location") or ""),
                kind=node_kind(n),
                callers=sorted(node_display_name(node_by_id.get(c), c) for c in all_callers.get(n["id"], set()))[:5],
                callees=sorted(node_display_name(node_by_id.get(c), c) for c in all_callees.get(n["id"], set()))[:5],
            )
            for n in sec_nodes[:30]
        ]
        mermaid = generate_section_flowchart(
            sid, str(sec.get("name", sid)), sec_nodes, sec_edges, "en", 1.0, max_diagram_nodes, max_diagram_edges,
        )
        out_sections.append(
            CallflowSection(
                id=sid,
                name=str(sec.get("name", sid)),
                communities=[str(c) for c in sec.get("communities", [])],
                node_count=len(sec_nodes),
                edge_count=len(sec_edges),
                keywords=section_keywords(sec_nodes, 5),
                key_files=key_files,
                diagram_nodes=diagram_nodes,
                diagram_edges=diagram_edges,
                call_rows=call_rows,
                mermaid=mermaid,
            )
        )

    snapshot.confirm_source()
    return NativeCallflowResponse(
        snapshot=snapshot.identity,
        project_name=snapshot.root.name or "repository",
        total_nodes=len(nodes),
        total_edges=len(edges),
        community_count=len(comm_idx),
        flow_chain=flow_chain,
        overview_mermaid=overview_mermaid,
        overview_edges=overview_edges,
        sections=out_sections,
    )


# Fixed internal worker for native helpers whose upstream CLI has no equivalent.
_EXPORT_WORKER = """
import html
import json
import re
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
from networkx.readwrite import json_graph
from graphify.analyze import god_nodes
from graphify.build import has_parallel_links
from graphify.cluster import label_communities_by_hub, score_all
from graphify.serve import _communities_from_graph, _read_graph
from graphify.exporters.html_large import to_large_html
from graphify.wiki import to_wiki

def _labels_for(graph, groups):
    hubs = label_communities_by_hub(graph, groups)
    labels = {}
    for cid, nodes in groups.items():
        name = str(graph.nodes[nodes[0]].get("community_name") or "").strip()
        labels[cid] = name if name and name != f"Community {cid}" else hubs.get(cid, f"Community {cid}")
    return labels

kind, source, destination = sys.argv[1:]
if kind == "offline-canvas":
    graph = _read_graph(source)
    groups = _communities_from_graph(graph)
    to_large_html(graph, groups, destination, community_labels=_labels_for(graph, groups))
elif kind == "wiki":
    raw = json.loads(Path(source).read_text(encoding="utf8"))
    links = list(raw.get("links") or raw.get("edges") or [])
    for link in links:
        if isinstance(link, dict):
            if "_src" in link:
                link["source"] = link["_src"]
            if "_tgt" in link:
                link["target"] = link["_tgt"]
    data = {**raw, "links": links, "directed": True}
    if has_parallel_links(links, directed=True):
        data["multigraph"] = True
    graph = json_graph.node_link_graph(data, edges="links")
    groups = _communities_from_graph(graph)
    if not groups:
        raise ValueError("Repository Wiki export requires clustered communities")
    labels = _labels_for(graph, groups)
    cohesion = score_all(graph, groups)
    gods = god_nodes(graph)
    # Only alter filename inputs. Native links continue to resolve by node ID.
    for hub in gods:
        node = graph.nodes[hub["id"]]
        path = str(node.get("source_file") or "")
        if path:
            slug = re.sub("[^A-Za-z0-9_.-]", "_", path)
            hub["label"] = f"{hub['label']}--{slug}"
    to_wiki(graph, groups, destination, community_labels=labels, cohesion=cohesion, god_nodes_data=gods)
    for page in Path(destination).glob("*.md"):
        content = page.read_text(encoding="utf8")
        lines = content.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("> God node · "):
                lines[i] = line.replace("> God node · ", "> Architectural hub · ", 1)
            elif line.startswith("> Auto-generated by graphify."):
                lines[i] = "> Start with a module, then inspect its architectural hubs."
            elif line == "## God Nodes":
                lines[i] = "## Architectural Hubs"
            elif line.startswith("*Part of the graphify knowledge wiki."):
                lines[i] = "Return to the [Wiki index](index.md)."
            elif line == "*Generated by [graphify](https://github.com/Graphify-Labs/graphify)*":
                lines[i] = "RI Repository Wiki"
        content = chr(10).join(lines) + chr(10)
        page.write_text(content, encoding="utf8", newline=chr(10))
elif kind == "callflow-html":
    content = Path(source).read_text(encoding="utf8")
    diagrams = re.findall(r'<div class="mermaid">\\s*(.*?)\\s*</div>', content, re.S)
    if not diagrams:
        raise ValueError("Call Flow output has no Mermaid diagrams")
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        archive.write(source, "callflow.html")
        for index, diagram in enumerate(diagrams, 1):
            archive.writestr(f"flow-{index:02d}.mmd", html.unescape(diagram) + "\\n")
"""


def _zip_directory(source: Path, destination: Path) -> None:
    size = 0
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            path = local_workspace_path(path)
            if path.is_dir():
                continue
            size += _regular(path, _MAX_EXPORT_BYTES).stat().st_size
            if size > _MAX_EXPORT_BYTES:
                raise GraphifyProductError(413, "export_limit", "Export bundle exceeds the local artifact limit")
            archive.write(path, path.relative_to(source).as_posix())


def _export_path(snapshot: GraphSnapshot, kind: ExportFormat) -> Path:
    identity = snapshot.identity
    # Downloads can remain open on Windows. Keep managed artifacts outside
    # the directory swapped by ProjectStore while retaining snapshot fencing.
    project = snapshot.root.parent
    managed = (snapshot.root.name == "c" and re.fullmatch(r"[0-9a-f]{12}", project.name)
               and local_workspace_path(project / "ledger.db").is_file())
    base = project / "exports" if managed else _workspace(snapshot.root)
    return local_workspace_path(
        base / f"ri2-{identity.snapshot_sequence}-{identity.graph_sha256[:16]}" / _EXPORT_NAMES[kind]
    )


def generate_export(snapshot: GraphSnapshot, kind: ExportFormat) -> Artifact:
    if kind == ExportFormat.SVG and not all(find_spec(pkg) for pkg in ("matplotlib", "PIL")):
        raise GraphifyProductError(501, "optional_dependency", "SVG requires matplotlib and Pillow")
    if snapshot.node_count > _MAX_EXPORT_NODES:
        raise GraphifyProductError(413, "export_limit", "Repository export exceeds the local node limit")
    destination = _export_path(snapshot, kind)
    marker = local_workspace_path(destination.with_suffix(destination.suffix + ".json"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=_workspace(snapshot.root), prefix="e-") as temporary:
        stage = Path(temporary)
        output = stage / _EXPORT_NAMES[kind]
        if kind == ExportFormat.NATIVE_OFFLINE_HTML:
            from ri.offline_html import inline_native_graph_html

            raw_html_path = snapshot.root / "graphify-presentation/graphify-out/graph.html"
            if not raw_html_path.is_file() or raw_html_path.with_name(".graph.html.stale").exists():
                raise GraphifyProductError(409, "presentation_missing", "Generate /api/presentation before exporting offline-html")
            try:
                raw_html_path = _regular(raw_html_path, _GRAPH_BYTES)
                inlined, _ = inline_native_graph_html(
                    raw_html_path.read_text(encoding="utf-8"),
                    corpus_id=snapshot.identity.corpus_id,
                    snapshot_hash=snapshot.identity.snapshot_hash,
                    snapshot_sequence=snapshot.identity.snapshot_sequence,
                    graph_sha256=snapshot.identity.graph_sha256,
                    representation=snapshot.identity.representation,
                    graphify_version=snapshot.identity.graphify_version,
                )
            except (OSError, ValueError) as exc:
                raise GraphifyProductError(502, "offline_html_failed", str(exc)) from exc
            output.write_text(inlined, encoding="utf-8", newline="\n")
        else:
            source = stage / "graph.json"
            source.write_bytes(snapshot.raw)
            command = ["export", kind.value, "--graph", str(source)]
            worker = kind in {ExportFormat.CANVAS, ExportFormat.WIKI}
            if kind == ExportFormat.CANVAS:
                command = [kind.value, str(source), str(output)]
            elif kind == ExportFormat.WIKI:
                command = [kind.value, str(source), str(stage / "wiki")]
            elif kind == ExportFormat.TREE:
                command = ["tree", "--graph", str(source), "--output", str(output)]
            elif kind == ExportFormat.CALLFLOW:
                command += ["--output", str(stage / "callflow.html"), "--lang", "en"]
            elif kind == ExportFormat.OBSIDIAN:
                command += ["--dir", str(stage / "obsidian")]
            elif kind == ExportFormat.CYPHER:
                command[1] = "neo4j"
            result = _native(command, stage, snapshot.root, worker=worker, timeout=45)
            if result.returncode:
                raise GraphifyProductError(502, "export_failed", f"Repository export failed (exit {result.returncode})")
            if kind in {ExportFormat.TREE, ExportFormat.CALLFLOW}:
                # Limit substitutions to generated template copy, never graph labels or citations.
                document = output if kind == ExportFormat.TREE else stage / "callflow.html"
                page = _regular(document, _MAX_EXPORT_BYTES).read_text(encoding="utf8")
                if kind == ExportFormat.TREE:
                    page = page.replace(" — graphify tree viewer</title>", " — RI Repository Tree</title>")
                    page = page.replace(" — graphify tree viewer</h1>", " — RI Repository Tree</h1>")
                else:
                    page = page.replace("Generated from graphify knowledge graph:", "Code Graph:")
                    page = page.replace("This section comes from graphify community clustering.",
                                        "This section groups related modules.")
                    page = page.replace(" · graphify callflow-html", " · RI Call Flow")
                document.write_text(page, encoding="utf8", newline="\n")
            if kind == ExportFormat.CALLFLOW:
                result = _native([kind.value, str(stage / "callflow.html"), str(output)], stage,
                                 snapshot.root, worker=True)
                if result.returncode:
                    raise GraphifyProductError(502, "export_failed", "Could not package the native Mermaid diagrams")
            elif kind in {ExportFormat.WIKI, ExportFormat.OBSIDIAN}:
                directory = stage / kind.value
                if not directory.is_dir() or not any(directory.iterdir()):
                    raise GraphifyProductError(502, "export_missing", "Source Analysis produced no bundle files")
                _zip_directory(directory, output)
        if not output.is_file():
            raise GraphifyProductError(502, "export_missing", "Source Analysis did not produce the expected artifact")
        if kind in {ExportFormat.CANVAS, ExportFormat.NATIVE_OFFLINE_HTML}:
            page = output.read_text(encoding="utf8")
            page = re.sub(r"<title>[^<]*</title>", "<title>RI Repository Visualization</title>",
                          page, count=1, flags=re.I)
            output.write_text(page, encoding="utf8", newline="\n")
        size = _regular(output, _MAX_EXPORT_BYTES).stat().st_size
        if not size:
            raise GraphifyProductError(502, "export_empty", "Source Analysis produced an empty artifact")
        snapshot.confirm_source()
        artifact = Artifact(
            snapshot=snapshot.identity, format=kind, filename=destination.name,
            url=f"/api/graphify/exports/{kind.value}", sha256=_digest(output), bytes=size,
            generated_at=datetime.now(timezone.utc), external_browser_assets=kind in {
                ExportFormat.TREE, ExportFormat.CALLFLOW,
            },
        )
        staged_marker = stage / "artifact.json"
        staged_marker.write_text(artifact.model_dump_json(), encoding="utf8")
        # An active Windows download can deny replacement. Reuse only after
        # regeneration and validation of both the stored bytes and snapshot.
        if destination.exists():
            try:
                _, previous = read_export(snapshot, kind)
            except GraphifyProductError as exc:
                if exc.code != "export_unavailable":
                    raise
            else:
                if previous.sha256 == artifact.sha256:
                    return previous
        try:
            output.replace(destination)
            staged_marker.replace(marker)
        except PermissionError as exc:
            raise GraphifyProductError(
                409, "export_busy", "Cannot publish the export. Close open downloads and retry."
            ) from exc
        return artifact


def read_export(snapshot: GraphSnapshot, kind: ExportFormat) -> tuple[Path, Artifact]:
    path = _export_path(snapshot, kind)
    marker = path.with_suffix(path.suffix + ".json")
    try:
        artifact = Artifact.model_validate_json(_regular(marker, 16_384).read_bytes())
        if (artifact.snapshot != snapshot.identity or artifact.format != kind
                or artifact.filename != path.name or _regular(path, _MAX_EXPORT_BYTES).stat().st_size != artifact.bytes
                or _digest(path) != artifact.sha256):
            raise ValueError("Artifact identity mismatch")
    except (OSError, ValueError) as exc:
        raise GraphifyProductError(404, "export_unavailable", "Generate the export for the current presentation") from exc
    return path, artifact

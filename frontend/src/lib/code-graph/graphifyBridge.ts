import {
  normalizeGraphifyEdgeDirection,
  type RawGraphEdgeRecord,
} from '@/lib/utils/identifiers';
import { backendFetch } from '@/lib/api/backend';
import type {
  ArchitectureDto,
  CodeGraphCommunityDto,
  CodeGraphExternalAuditDto,
  CodeGraphQueryNodeDto,
  CodeGraphQueryResponseDto,
  CodeGraphSummaryDto,
  QueryResultDto,
} from '@/lib/api/types';

/**
 * Pure HTTP adapter delegating all Graphify Code Graph presentation, queries,
 * offline-canvas generation, and freshness checks to workspace/product/backend.
 * Zero local Python subprocesses or filesystem reads remain here.
 */

export class BridgeHttpError extends Error {
  status: number;
  code: string | null;

  constructor(status: number, message: string, code: string | null = null) {
    super(message);
    this.name = 'BridgeHttpError';
    this.status = status;
    this.code = code;
  }
}

async function parseErrorDetail(res: Response): Promise<{ code: string | null; message: string }> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    const d = body?.detail;
    if (typeof d === 'string') return { code: null, message: d };
    if (d && typeof d === 'object' && !Array.isArray(d)) {
      const rec = d as { code?: unknown; message?: unknown };
      return {
        code: typeof rec.code === 'string' ? rec.code : null,
        message: typeof rec.message === 'string' ? rec.message : JSON.stringify(d),
      };
    }
  } catch {
    // ignore non-JSON body
  }
  return { code: null, message: res.statusText || `HTTP ${res.status}` };
}

export function auditRawHtmlDependencies(rawHtml: string): {
  externalUrls: string[];
  sriHashes: string[];
  isSelfContained: boolean;
} {
  const urls: string[] = [];
  const sri: string[] = [];
  const scriptSrcRe = /<script[^>]+src=["']([^"']+)["'][^>]*>/gi;
  let match: RegExpExecArray | null = scriptSrcRe.exec(rawHtml);
  while (match !== null) {
    const src = match[1] ?? '';
    if (/^https?:\/\//i.test(src)) {
      urls.push(src);
    }
    const integ = /integrity=["']([^"']+)["']/i.exec(match[0]);
    if (integ?.[1]) sri.push(integ[1]);
    match = scriptSrcRe.exec(rawHtml);
  }
  return {
    externalUrls: urls,
    sriHashes: sri,
    isSelfContained: urls.length === 0,
  };
}

async function fetchBackendJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await backendFetch(path, {
    ...init,
    cache: 'no-store',
    headers: {
      'Cache-Control': 'no-store',
      'X-RI-Cache-Bypass': '1',
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const { code, message } = await parseErrorDetail(res);
    throw new BridgeHttpError(res.status, message, code);
  }
  return res.json() as Promise<T>;
}

async function fetchPresentationArtifact(
  artifact: 'graph.json' | 'graph.html' | 'GRAPH_REPORT.md',
): Promise<{ status: number; text: string | null }> {
  const res = await backendFetch('/api/presentation/' + artifact);
  if (res.status === 404 || res.status === 409) {
    return { status: res.status, text: null };
  }
  if (!res.ok) {
    const { code, message } = await parseErrorDetail(res);
    throw new BridgeHttpError(res.status, message, code);
  }
  return { status: res.status, text: await res.text() };
}

interface RawGraphNode {
  id?: string;
  label?: string;
  source_file?: string;
  file_type?: string;
  community?: number;
}

interface RawGraphPayload {
  nodes?: RawGraphNode[];
  links?: RawGraphEdgeRecord[];
  edges?: RawGraphEdgeRecord[];
}

export async function getCodeGraphSummary(): Promise<CodeGraphSummaryDto> {
  const st = await fetchBackendJson<{ status: string; corpus_root?: string | null }>('/api/status');
  const corpusRoot = st.corpus_root ?? null;
  const emptyAudit: CodeGraphExternalAuditDto = {
    raw_html_exists: false,
    offline_html_exists: false,
    native_offline_html_exists: false,
    is_raw_html_self_contained: false,
    external_script_urls: [],
    pinned_sri_hashes: [],
    note: 'No presentation export found yet.',
  };

  if (!corpusRoot || st.status === 'UNINITIALIZED') {
    return {
      status: 'uninitialized',
      corpus_root: corpusRoot,
      presentation_dir: null,
      node_count: 0,
      edge_count: 0,
      community_count: 0,
      communities: [],
      report_markdown: null,
      external_audit: emptyAudit,
      message: 'Backend is UNINITIALIZED. Bootstrap a codebase first.',
    };
  }

  // Authoritative freshness check via backend clustered architecture endpoint
  let arch: ArchitectureDto | null = null;
  try {
    arch = await fetchBackendJson<ArchitectureDto>('/api/graphify/architecture');
  } catch (err) {
    if (err instanceof BridgeHttpError && err.status === 409) {
      const code = err.code ?? '';
      const isStale = code === 'source_changed' || code === 'presentation_stale';
      return {
        status: isStale ? 'stale' : 'not_generated',
        corpus_root: corpusRoot,
        presentation_dir: `${corpusRoot}/graphify-presentation/graphify-out`,
        node_count: 0,
        edge_count: 0,
        community_count: 0,
        communities: [],
        report_markdown: null,
        external_audit: emptyAudit,
        error_code: code || null,
        message: err.message,
      };
    }
    throw err;
  }

  const [graphJsonRes, rawHtmlRes, reportRes, offlineRes, nativeOfflineRes] = await Promise.all([
    fetchPresentationArtifact('graph.json'),
    fetchPresentationArtifact('graph.html'),
    fetchPresentationArtifact('GRAPH_REPORT.md'),
    backendFetch('/api/graphify/exports/offline-canvas'),
    backendFetch('/api/graphify/exports/offline-html'),
  ]);

  const rawJson = graphJsonRes.text
    ? (JSON.parse(graphJsonRes.text) as RawGraphPayload)
    : null;
  const nodes = rawJson?.nodes ?? [];
  const sampleMap = new Map<number, string[]>();
  for (const n of nodes) {
    const cid = typeof n.community === 'number' ? n.community : 0;
    const arr = sampleMap.get(cid) ?? [];
    if (arr.length < 6) arr.push(String(n.label ?? n.id ?? ''));
    sampleMap.set(cid, arr);
  }

  const communities: CodeGraphCommunityDto[] = arch.communities.map((c) => ({
    community_id: c.id,
    node_count: c.member_count,
    sample_labels: sampleMap.get(c.id) ?? [c.hub_label].filter(Boolean),
    label: c.label,
    hub_label: c.hub_label,
    cohesion: c.cohesion,
  }));

  const rawHtmlText = rawHtmlRes.text;
  const hasRawHtml = rawHtmlText !== null;
  const hasOfflineHtml = offlineRes.ok;
  const hasNativeOfflineHtml = nativeOfflineRes.ok;
  const audited = hasRawHtml
    ? auditRawHtmlDependencies(rawHtmlText)
    : { externalUrls: [], sriHashes: [], isSelfContained: false };

  return {
    status: 'available',
    corpus_root: corpusRoot,
    presentation_dir: `${corpusRoot}/graphify-presentation/graphify-out`,
    node_count: arch.nodes,
    edge_count: arch.edges,
    community_count: arch.communities.length,
    communities,
    report_markdown: reportRes.text,
    external_audit: {
      raw_html_exists: hasRawHtml,
      offline_html_exists: hasOfflineHtml,
      native_offline_html_exists: hasNativeOfflineHtml,
      is_raw_html_self_contained: audited.isSelfContained,
      external_script_urls: audited.externalUrls,
      pinned_sri_hashes: audited.sriHashes,
      note: audited.isSelfContained
        ? 'No external script dependencies found in graph.html.'
        : hasNativeOfflineHtml
          ? `Legacy HTML export references external script assets (${audited.externalUrls.join(', ')}) and is NOT self-contained offline. RI defaults to the self-contained interactive export (/api/graphify/exports/offline-html, verified inlined vis-network@9.1.6); the offline Canvas 2D export (/api/graphify/exports/offline-canvas) remains available.`
          : `Legacy HTML export references external script assets (${audited.externalUrls.join(', ')}) and is NOT self-contained offline. RI defaults to the self-contained interactive export (/api/graphify/exports/offline-html, auto-generated on first view if missing); the offline Canvas 2D export (/api/graphify/exports/offline-canvas) remains available.`,
    },
  };
}

export async function generateCodeGraphForBoundCorpus(): Promise<CodeGraphSummaryDto> {
  // 1. Generate clustered graph.json, graph.html, GRAPH_REPORT.md
  await fetchBackendJson<Record<string, string>>('/api/presentation', {
    method: 'POST',
    body: JSON.stringify({}),
  });
  // 2. Generate verified zero-external-asset Offline Canvas export on backend Python 3.12.16
  await fetchBackendJson<unknown>('/api/graphify/exports/offline-canvas', {
    method: 'POST',
    body: JSON.stringify({}),
  });
  // 3. Generate verified self-contained native interactive HTML (inlined vis-network@9.1.6)
  await fetchBackendJson<unknown>('/api/graphify/exports/offline-html', {
    method: 'POST',
    body: JSON.stringify({}),
  });
  return getCodeGraphSummary();
}

export async function readCodeGraphHtmlArtifact(
  renderer: 'native-offline' | 'offline' | 'vis',
): Promise<{
  html: string;
  isOfflineSelfContained: boolean;
}> {
  if (renderer === 'vis') {
    // Verify current snapshot freshness first
    await fetchBackendJson<ArchitectureDto>('/api/graphify/architecture');
    const vis = await fetchPresentationArtifact('graph.html');
    if (!vis.text) {
      throw new BridgeHttpError(404, 'Upstream graph.html artifact unavailable.');
    }
    return { html: vis.text, isOfflineSelfContained: false };
  }

  const exportPath =
    renderer === 'native-offline'
      ? '/api/graphify/exports/offline-html'
      : '/api/graphify/exports/offline-canvas';
  let res = await backendFetch(exportPath);
  if (res.status === 404) {
    // Auto-build verified offline export on demand if clustered presentation exists
    await fetchBackendJson<unknown>(exportPath, {
      method: 'POST',
      body: JSON.stringify({}),
    });
    res = await backendFetch(exportPath);
  }
  if (!res.ok) {
    const { code, message } = await parseErrorDetail(res);
    throw new BridgeHttpError(res.status, message, code);
  }
  return { html: await res.text(), isOfflineSelfContained: true };
}

export async function runCodeGraphQuery(params: {
  mode: string;
  q: string;
  target?: string;
  depth?: number;
}): Promise<CodeGraphQueryResponseDto> {
  // Fetch authoritative clustered graph JSON over HTTP for node/edge metadata,
  // while delegating structural traversal to backend POST /api/graphify/query.
  const graphRes = await fetchPresentationArtifact('graph.json');
  const raw = graphRes.text ? (JSON.parse(graphRes.text) as RawGraphPayload) : { nodes: [], edges: [] };
  const rawNodes = raw.nodes ?? [];
  const rawEdges = (raw.links ?? raw.edges ?? []).map(normalizeGraphifyEdgeDirection);

  const degMap = new Map<string, number>();
  for (const e of rawEdges) {
    degMap.set(e.source, (degMap.get(e.source) ?? 0) + 1);
    degMap.set(e.target, (degMap.get(e.target) ?? 0) + 1);
  }
  const toNodeDto = (n: RawGraphNode): CodeGraphQueryNodeDto => {
    const id = String(n.id ?? '');
    return {
      id,
      label: String(n.label ?? id),
      source_file: String(n.source_file ?? ''),
      file_type: String(n.file_type ?? ''),
      community: typeof n.community === 'number' ? n.community : null,
      degree: degMap.get(id) ?? 0,
    };
  };

  if (params.mode === 'search') {
    const needle = params.q.trim().toLowerCase();
    const matched = rawNodes
      .filter((n) => {
        const hay = `${n.id ?? ''} ${n.label ?? ''} ${n.source_file ?? ''}`.toLowerCase();
        return hay.includes(needle);
      })
      .slice(0, 100)
      .map(toNodeDto);
    const ids = new Set(matched.map((n) => n.id));
    const subEdges = rawEdges.filter((e) => ids.has(e.source) && ids.has(e.target));
    return {
      mode: 'search',
      query: params.q,
      nodes: matched,
      edges: subEdges,
      note: matched.length === 0 ? `No nodes matched "${params.q}".` : undefined,
    };
  }

  const backendOp =
    params.mode === 'node'
      ? 'explain'
      : params.mode === 'bfs' || params.mode === 'dfs'
        ? 'query'
        : params.mode === 'path'
          ? 'path'
          : 'affected';

  const reqBody: Record<string, unknown> = {
    operation: backendOp,
    name: params.q,
    depth: Math.max(1, Math.min(params.depth ?? 2, 6)),
  };
  if (params.mode === 'bfs' || params.mode === 'dfs') {
    reqBody.traversal = params.mode;
  }
  if (params.mode === 'path') {
    reqBody.target = params.target ?? '';
    reqBody.direction = 'undirected';
  }

  const native = await fetchBackendJson<QueryResultDto>('/api/graphify/query', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(reqBody),
  });

  // Match mentioned nodes cleanly while returning exact backend CLI output
  const needle = params.q.trim().toLowerCase();
  const focusNodes = rawNodes.filter((n) => {
    const id = String(n.id ?? '').toLowerCase();
    const lbl = String(n.label ?? '').toLowerCase();
    return id === needle || lbl === needle || native.text.toLowerCase().includes(lbl || id);
  });
  const focusIds = new Set(focusNodes.map((n) => String(n.id ?? '')));
  const focusEdges = rawEdges.filter((e) => focusIds.has(e.source) || focusIds.has(e.target)).slice(0, 120);

  return {
    mode: params.mode as CodeGraphQueryResponseDto['mode'],
    query: params.q,
    nodes: focusNodes.slice(0, 60).map(toNodeDto),
    edges: focusEdges,
    native_text: native.text,
    native_outcome: native.outcome,
    snapshot: native.snapshot,
    note: native.outcome !== 'ok' ? `${native.outcome}: ${native.text}` : undefined,
  };
}

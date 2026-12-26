import type {
  AnswerCapabilitiesDto,
  AnswerJobDto,
  AnswerProvider,
  ArchitectureDto,
  AssertionModelDto,
  BeliefDetailResponseDto,
  BeliefModelDto,
  BootstrapRequestDto,
  BootstrapResponseDto,
  CapabilitiesDto,
  ChangeDiffDto,
  ChangeImpactDto,
  CodeGraphQueryResponseDto,
  CodeGraphSummaryDto,
  DependencyAdjacentDto,
  DependencyGraphResponseDto,
  DependencyInventoryDto,
  DependencyLineageDto,
  DependencySummaryDto,
  DerivedBeliefDetailDto,
  DerivedBeliefViewDto,
  DerivedMetricsUnavailableDto,
  DerivedReconcileResponseDto,
  EvalMetricsDto,
  ExportArtifactDto,
  ExportFormat,
  GitStatusDto,
  IncrementalPreviewDto,
  MarkdownPageDto,
  McpHealthDto,
  MergePreviewResponseDto,
  NativeCallflowDto,
  NativeFilePreviewDto,
  NativePreviewCapabilitiesDto,
  NativeTreeDto,
  QueryRequestDto,
  QueryResultDto,
  ProjectDto,
  ProjectResearchResponseDto,
  ProjectsResponseDto,
  ProjectChangesDto,
  ProjectIntegrationsDto,
  ProjectOperationDto,
  ProjectSourceDto,
  ProjectSourcesDto,
  ReconcileRequestDto,
  ReconcileResponseDto,
  RegisterDerivedRuleRequestDto,
  RegisterDerivedRuleResponseDto,
  StatusResponseDto,
  WatchStatusDto,
  WikiSearchDto,
  WorkMemoryStateDto,
} from './types';

export interface ValidationIssue {
  loc: string[];
  msg: string;
  type: string;
}

export class ApiError extends Error {
  status: number;
  detail: string;
  errorCode: string | null;
  validationIssues: ValidationIssue[];

  constructor(
    status: number,
    detail: string,
    errorCode: string | null = null,
    validationIssues: ValidationIssue[] = [],
  ) {
    super(`API error ${status}: ${detail}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.errorCode = errorCode;
    this.validationIssues = validationIssues;
  }
}

export interface ApiFetchOptions {
  bypassCache?: boolean;
}

function parseFastApiDetail(raw: unknown, fallback: string): {
  detail: string;
  errorCode: string | null;
  validationIssues: ValidationIssue[];
} {
  if (!raw || typeof raw !== 'object') {
    return { detail: fallback, errorCode: null, validationIssues: [] };
  }
  const d = (raw as { detail?: unknown }).detail;
  if (typeof d === 'string' && d.trim()) {
    return { detail: d, errorCode: null, validationIssues: [] };
  }
  if (d && typeof d === 'object' && !Array.isArray(d)) {
    const obj = d as { code?: unknown; message?: unknown };
    const code = typeof obj.code === 'string' ? obj.code : null;
    const msg = typeof obj.message === 'string' ? obj.message : JSON.stringify(d);
    return { detail: msg, errorCode: code, validationIssues: [] };
  }
  if (Array.isArray(d)) {
    const issues: ValidationIssue[] = d.map((item) => {
      const rec = (item && typeof item === 'object' ? item : {}) as {
        loc?: unknown;
        msg?: unknown;
        type?: unknown;
      };
      return {
        loc: Array.isArray(rec.loc) ? rec.loc.map((x) => String(x)) : [],
        msg: typeof rec.msg === 'string' ? rec.msg : JSON.stringify(item),
        type: typeof rec.type === 'string' ? rec.type : 'validation_error',
      };
    });
    const combined = issues
      .map((i) => (i.loc.length ? `${i.loc.join('.')}: ${i.msg}` : i.msg))
      .join('; ');
    return {
      detail: combined || fallback,
      errorCode: 'validation_error',
      validationIssues: issues,
    };
  }
  return { detail: fallback, errorCode: null, validationIssues: [] };
}

async function apiFetch<T>(
  path: string,
  options?: RequestInit & ApiFetchOptions,
): Promise<T> {
  const url = path;
  const { bypassCache, ...fetchOpts } = options ?? {};
  const extraHeaders: Record<string, string> = bypassCache
    ? { 'X-RI-Cache-Bypass': '1' }
    : {};
  const res = await fetch(url, {
    ...fetchOpts,
    headers: {
      'Cache-Control': 'no-store',
      'Content-Type': 'application/json',
      ...extraHeaders,
      ...(fetchOpts.headers ?? {}),
    },
  });

  if (!res.ok) {
    let parsed: ReturnType<typeof parseFastApiDetail> = {
      detail: res.statusText || `HTTP ${res.status}`,
      errorCode: null,
      validationIssues: [],
    };
    try {
      const body = (await res.json()) as unknown;
      parsed = parseFastApiDetail(body, parsed.detail);
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(res.status, parsed.detail, parsed.errorCode, parsed.validationIssues);
  }

  return res.json() as Promise<T>;
}

async function apiFetchText(path: string, options?: ApiFetchOptions): Promise<string> {
  const url = path;
  const extraHeaders: Record<string, string> = options?.bypassCache
    ? { 'X-RI-Cache-Bypass': '1' }
    : {};
  const res = await fetch(url, {
    cache: 'no-store',
    headers: { 'Cache-Control': 'no-store', ...extraHeaders },
  });
  if (!res.ok) {
    let parsed: ReturnType<typeof parseFastApiDetail> = {
      detail: res.statusText || `HTTP ${res.status}`,
      errorCode: null,
      validationIssues: [],
    };
    try {
      const body = (await res.json()) as unknown;
      parsed = parseFastApiDetail(body, parsed.detail);
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(res.status, parsed.detail, parsed.errorCode, parsed.validationIssues);
  }
  return res.text();
}

/** Encode each path segment so literal '/', ':', '@', and '%2F' survive cleanly */
export function encodePathId(id: string): string {
  return id
    .split('/')
    .map((segment) => encodeURIComponent(segment))
    .join('/');
}

// ── Knowledge State & History ─────────────────────────────────────────────────

export function fetchStatus(options?: ApiFetchOptions): Promise<StatusResponseDto> {
  return apiFetch<StatusResponseDto>('/api/status', options);
}

export function fetchProjects(signal?: AbortSignal): Promise<ProjectsResponseDto> {
  return apiFetch('/api/projects', { signal });
}

export function importProject(path: string, name?: string): Promise<ProjectDto> {
  return apiFetch('/api/projects', { method: 'POST', body: JSON.stringify({ path, name }) });
}

export function fetchProject(projectId: string, signal?: AbortSignal): Promise<ProjectDto> {
  return apiFetch(projectPath(projectId), { signal });
}

function projectPath(projectId: string): string {
  return '/api/projects/' + encodeURIComponent(projectId);
}

export function startProjectOperation(projectId: string, kind: 'index' | 'refresh'): Promise<ProjectOperationDto> {
  return apiFetch(projectPath(projectId) + '/operations', { method: 'POST', body: JSON.stringify({ kind }) });
}

export async function runProjectOperationAndWait(
  projectId: string,
  kind: 'index' | 'refresh',
  options?: { pollIntervalMs?: number; timeoutMs?: number },
): Promise<ProjectOperationDto> {
  const started = await startProjectOperation(projectId, kind);
  let current = started;
  const pollMs = options?.pollIntervalMs ?? 600;
  const deadline = Date.now() + (options?.timeoutMs ?? 180_000);
  while (current.state === 'queued' || current.state === 'running') {
    if (Date.now() > deadline) {
      throw new Error(`Timed out waiting for project ${kind} operation.`);
    }
    await new Promise((resolve) => setTimeout(resolve, pollMs));
    const detail = await fetchProject(projectId);
    const match = detail.operation;
    if (!match || match.id !== started.id) {
      throw new Error(`Lost track of project ${kind} operation.`);
    }
    current = match;
  }
  if (current.state !== 'succeeded') {
    throw new Error(current.error ?? `Project ${kind} ended with state: ${current.state}`);
  }
  return current;
}

export function cancelProjectOperation(projectId: string, operationId: string): Promise<ProjectOperationDto> {
  return apiFetch(projectPath(projectId) + '/operations/' + encodeURIComponent(operationId) + '/cancel', {
    method: 'POST',
  });
}

export function fetchProjectSources(
  projectId: string, prefix: string, offset: number, signal?: AbortSignal,
): Promise<ProjectSourcesDto> {
  const params = new URLSearchParams({ prefix, offset: String(offset), limit: '100' });
  return apiFetch(projectPath(projectId) + '/sources?' + params, { signal });
}

export function fetchProjectSource(
  projectId: string, path: string, line: number, signal?: AbortSignal,
): Promise<ProjectSourceDto> {
  const params = new URLSearchParams({ path, line: String(line), before: '12', after: '70' });
  return apiFetch(projectPath(projectId) + '/source?' + params, { signal });
}

export function fetchProjectChanges(projectId: string, signal?: AbortSignal): Promise<ProjectChangesDto> {
  return apiFetch(projectPath(projectId) + '/changes', { signal });
}

export function fetchProjectIntegrations(projectId: string): Promise<ProjectIntegrationsDto> {
  return apiFetch(projectPath(projectId) + '/integrations');
}

export function fetchBeliefs(status?: string, options?: ApiFetchOptions): Promise<BeliefModelDto[]> {
  const params = status ? `?status=${encodeURIComponent(status)}` : '';
  return apiFetch<BeliefModelDto[]>(`/api/beliefs${params}`, options);
}

export function fetchBeliefDetail(
  beliefId: string,
  options?: ApiFetchOptions,
): Promise<BeliefDetailResponseDto> {
  return apiFetch<BeliefDetailResponseDto>(
    `/api/beliefs/${encodePathId(beliefId)}`,
    options,
  );
}

export function fetchAssertions(
  sourceFile?: string,
  kind?: string,
  options?: ApiFetchOptions,
): Promise<AssertionModelDto[]> {
  const params = new URLSearchParams();
  if (sourceFile) params.set('source_file', sourceFile);
  if (kind) params.set('kind', kind);
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiFetch<AssertionModelDto[]>(`/api/assertions${qs}`, options);
}

export function fetchDependencies(options?: ApiFetchOptions): Promise<DependencyGraphResponseDto> {
  return apiFetch<DependencyGraphResponseDto>('/api/dependencies', options);
}

export function fetchDependencySummary(signal?: AbortSignal): Promise<DependencySummaryDto> {
  return apiFetch('/api/dependencies/summary', { signal });
}

export function fetchDependencyInventory(query: URLSearchParams, signal: AbortSignal): Promise<DependencyInventoryDto> {
  return apiFetch('/api/dependencies/inventory?' + query, { signal });
}

export function fetchDependencyLineage(query: URLSearchParams, signal: AbortSignal): Promise<DependencyLineageDto> {
  return apiFetch('/api/dependencies/lineage?' + query, { signal });
}

export function fetchDependencyAdjacent(query: URLSearchParams, signal?: AbortSignal): Promise<DependencyAdjacentDto> {
  return apiFetch('/api/dependencies/adjacent?' + query, { signal });
}

export function fetchHistorySystem(asOf: string): Promise<BeliefModelDto[]> {
  return apiFetch<BeliefModelDto[]>(`/api/history/system?as_of=${encodeURIComponent(asOf)}`);
}

export function fetchHistoryValid(
  asOf: string,
  systemTime?: string,
): Promise<BeliefModelDto[]> {
  const params = new URLSearchParams({ as_of: asOf });
  if (systemTime) params.set('system_time', systemTime);
  return apiFetch<BeliefModelDto[]>(`/api/history/valid?${params.toString()}`);
}

export function postBootstrap(req: BootstrapRequestDto): Promise<BootstrapResponseDto> {
  return apiFetch<BootstrapResponseDto>('/api/bootstrap', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

export function postReconcile(req: ReconcileRequestDto): Promise<ReconcileResponseDto> {
  return apiFetch<ReconcileResponseDto>('/api/reconcile', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

// ── Derived-Belief Endpoints ──────────────────────────────────────────────────

export function fetchDerivedBeliefs(
  status?: string,
  options?: ApiFetchOptions,
): Promise<DerivedBeliefViewDto[]> {
  const params = status ? `?status=${encodeURIComponent(status)}` : '';
  return apiFetch<DerivedBeliefViewDto[]>(`/api/derived${params}`, options);
}

export function fetchDerivedBeliefDetail(
  beliefId: string,
  options?: ApiFetchOptions,
): Promise<DerivedBeliefDetailDto> {
  return apiFetch<DerivedBeliefDetailDto>(
    `/api/derived/${encodePathId(beliefId)}`,
    options,
  );
}

export function postRegisterDerivedRule(
  req: RegisterDerivedRuleRequestDto,
): Promise<RegisterDerivedRuleResponseDto> {
  return apiFetch<RegisterDerivedRuleResponseDto>('/api/derived/register', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

export function fetchDerivedMetrics(
  options?: ApiFetchOptions,
): Promise<EvalMetricsDto | DerivedMetricsUnavailableDto> {
  return apiFetch<EvalMetricsDto | DerivedMetricsUnavailableDto>('/api/derived-metrics', options);
}

/** Snapshot-bound Research API v1 (Codex closure contract). */
export function fetchProjectResearch(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectResearchResponseDto> {
  return apiFetch<ProjectResearchResponseDto>(projectPath(projectId) + '/v1/research', { signal });
}

export function postDerivedReconcile(
  req: ReconcileRequestDto,
): Promise<DerivedReconcileResponseDto> {
  return apiFetch<DerivedReconcileResponseDto>('/api/derived/reconcile', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

// ── Graphify 0.9.129 Product Backend Endpoints ────────────────────────────────

export function fetchGraphifyCapabilities(options?: ApiFetchOptions): Promise<CapabilitiesDto> {
  return apiFetch<CapabilitiesDto>('/api/graphify/capabilities', options);
}

export function fetchGraphifyArchitecture(
  community?: number | null,
  options?: ApiFetchOptions,
): Promise<ArchitectureDto> {
  const qs = community !== null && community !== undefined ? `?community=${community}` : '';
  return apiFetch<ArchitectureDto>(`/api/graphify/architecture${qs}`, options);
}

export function postGraphifyQuery(req: QueryRequestDto): Promise<QueryResultDto> {
  return apiFetch<QueryResultDto>('/api/graphify/query', {
    method: 'POST',
    body: JSON.stringify(req),
  });
}

export function postPresentation(): Promise<Record<string, string>> {
  return apiFetch<Record<string, string>>('/api/presentation', {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export function fetchPresentationText(
  artifact: 'graph.json' | 'graph.html' | 'GRAPH_REPORT.md',
  options?: ApiFetchOptions,
): Promise<string> {
  return apiFetchText(`/api/presentation/${artifact}`, options);
}

export function postGraphifyExport(format: ExportFormat | string): Promise<ExportArtifactDto> {
  return apiFetch<ExportArtifactDto>(`/api/graphify/exports/${encodeURIComponent(format)}`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export function postIncrementalPreview(): Promise<IncrementalPreviewDto> {
  return apiFetch<IncrementalPreviewDto>('/api/graphify/incremental-preview', {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

// ── Compatible Code-Graph Summary / HTML Wrapper Routes (HTTP-Backed) ────────

export function fetchCodeGraphSummary(): Promise<CodeGraphSummaryDto> {
  return apiFetch<CodeGraphSummaryDto>('/api/code-graph');
}

export function postGenerateCodeGraph(): Promise<CodeGraphSummaryDto> {
  return apiFetch<CodeGraphSummaryDto>('/api/code-graph', {
    method: 'POST',
    body: JSON.stringify({ action: 'generate' }),
  });
}

export function queryCodeGraph(params: {
  mode: 'search' | 'node' | 'bfs' | 'dfs' | 'path' | 'affected';
  q: string;
  target?: string;
  depth?: number;
}): Promise<CodeGraphQueryResponseDto> {
  const sp = new URLSearchParams({ mode: params.mode, q: params.q });
  if (params.target) sp.set('target', params.target);
  if (params.depth != null) sp.set('depth', String(params.depth));
  return apiFetch<CodeGraphQueryResponseDto>(`/api/code-graph/query?${sp.toString()}`);
}

// ── RI-016A/B Ask RI, Wiki, Git & Diff, MCP Health, Native Preview & P1 Workflows ──

export function fetchAnswerCapabilities(projectId: string, signal?: AbortSignal): Promise<AnswerCapabilitiesDto> {
  return apiFetch(projectPath(projectId) + '/answers/capabilities', { signal });
}

export function fetchProjectTree(projectId: string, signal?: AbortSignal): Promise<NativeTreeDto> {
  return apiFetch(projectPath(projectId) + '/tree', { signal });
}

export function fetchProjectCallflow(projectId: string, maxSections = 12, signal?: AbortSignal): Promise<NativeCallflowDto> {
  return apiFetch(projectPath(projectId) + '/callflow?max_sections=' + maxSections, { signal });
}

export function postProjectQuestion(
  projectId: string,
  question: string,
  provider: AnswerProvider = 'structural',
  model?: string | null,
): Promise<AnswerJobDto> {
  const payload: { question: string; provider: AnswerProvider; model?: string } = { question, provider };
  if (model && model.trim()) {
    payload.model = model.trim();
  }
  return apiFetch(projectPath(projectId) + '/answers', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function fetchAnswerJob(projectId: string, jobId: string, signal?: AbortSignal): Promise<AnswerJobDto> {
  return apiFetch(projectPath(projectId) + '/answers/' + encodeURIComponent(jobId), { signal });
}

export function cancelAnswerJob(projectId: string, jobId: string): Promise<AnswerJobDto> {
  return apiFetch(projectPath(projectId) + '/answers/' + encodeURIComponent(jobId) + '/cancel', {
    method: 'POST',
  });
}

export function postPrepareWiki(projectId: string): Promise<ExportArtifactDto> {
  return apiFetch(projectPath(projectId) + '/wiki', { method: 'POST', body: '{}' });
}

export function searchWikiPages(
  projectId: string,
  q = '',
  offset = 0,
  limit = 20,
  signal?: AbortSignal,
): Promise<WikiSearchDto> {
  const sp = new URLSearchParams({ q, offset: String(offset), limit: String(limit) });
  return apiFetch(projectPath(projectId) + '/wiki?' + sp, { signal });
}

export function fetchWikiPage(
  projectId: string,
  path: string,
  line = 1,
  limit = 120,
  signal?: AbortSignal,
): Promise<MarkdownPageDto> {
  const sp = new URLSearchParams({ path, line: String(line), limit: String(limit) });
  return apiFetch(projectPath(projectId) + '/wiki/page?' + sp, { signal });
}

export function fetchArchitectureDocument(
  projectId: string,
  line = 1,
  limit = 120,
  signal?: AbortSignal,
): Promise<MarkdownPageDto> {
  const sp = new URLSearchParams({ line: String(line), limit: String(limit) });
  return apiFetch(projectPath(projectId) + '/architecture-document?' + sp, { signal });
}

export function fetchProjectGitStatus(projectId: string, signal?: AbortSignal): Promise<GitStatusDto> {
  return apiFetch(projectPath(projectId) + '/git', { signal });
}

export function fetchProjectChangeImpact(
  projectId: string,
  limit = 100,
  signal?: AbortSignal,
): Promise<ChangeImpactDto> {
  return apiFetch(projectPath(projectId) + '/change-impact?limit=' + String(limit), { signal });
}

export function fetchProjectChangeDiff(
  projectId: string,
  path: string,
  signal?: AbortSignal,
): Promise<ChangeDiffDto> {
  return apiFetch(projectPath(projectId) + '/change-diff?' + new URLSearchParams({ path }), { signal });
}

export function postMcpHealthProbe(projectId: string): Promise<McpHealthDto> {
  return apiFetch(projectPath(projectId) + '/mcp/health', { method: 'POST', body: '{}' });
}

export function fetchNativePreviewCapabilities(
  projectId: string,
  signal?: AbortSignal,
): Promise<NativePreviewCapabilitiesDto> {
  return apiFetch(projectPath(projectId) + '/native-preview/capabilities', { signal });
}

export function fetchNativeFilePreview(
  projectId: string,
  path: string,
  signal?: AbortSignal,
): Promise<NativeFilePreviewDto> {
  return apiFetch(projectPath(projectId) + '/native-preview?' + new URLSearchParams({ path }), { signal });
}

export function postMergePreview(projectIds: string[]): Promise<MergePreviewResponseDto> {
  return apiFetch('/api/projects/merge-preview', {
    method: 'POST',
    body: JSON.stringify({ project_ids: projectIds }),
  });
}

export function fetchWatchStatus(projectId: string, signal?: AbortSignal): Promise<WatchStatusDto> {
  return apiFetch(projectPath(projectId) + '/watch', { signal });
}

export function postWatchStart(
  projectId: string,
  autoReconcile: boolean,
  debounceSeconds = 5,
): Promise<WatchStatusDto> {
  return apiFetch(projectPath(projectId) + '/watch/start', {
    method: 'POST',
    body: JSON.stringify({ auto_reconcile: autoReconcile, debounce_seconds: debounceSeconds }),
  });
}

export function postWatchStop(projectId: string): Promise<WatchStatusDto> {
  return apiFetch(projectPath(projectId) + '/watch/stop', { method: 'POST', body: '{}' });
}

export function fetchWorkMemory(projectId: string, signal?: AbortSignal): Promise<WorkMemoryStateDto> {
  return apiFetch(projectPath(projectId) + '/work-memory', { signal });
}

export function postWorkMemory(
  projectId: string,
  payload: {
    question: string;
    answer: string;
    source_nodes?: string[];
    outcome?: 'useful' | 'dead_end' | 'corrected';
    correction?: string;
    source_snapshot_hash?: string;
    corpus_id?: string;
  },
): Promise<WorkMemoryStateDto> {
  return apiFetch(projectPath(projectId) + '/work-memory', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

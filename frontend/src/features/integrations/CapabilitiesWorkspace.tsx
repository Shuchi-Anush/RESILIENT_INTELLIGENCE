'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  ApiError,
  fetchGraphifyCapabilities,
  fetchNativeFilePreview,
  fetchNativePreviewCapabilities,
  fetchProjectIntegrations,
  fetchProjectSources,
  fetchStatus,
  fetchWorkMemory,
  postMcpHealthProbe,
} from '@/lib/api/client';
import type {
  CapabilitiesDto,
  McpHealthDto,
  NativeFilePreviewDto,
  NativePreviewCapabilitiesDto,
  ProjectIntegrationsDto,
  StatusResponseDto,
  WorkMemoryStateDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { formatRiTerm } from '@/lib/utils/identifiers';
import StatusBadge from '@/components/ui/StatusBadge';

const MCP_TOOLS_13 = [
  'query_graph',
  'affected',
  'get_node',
  'get_section',
  'get_neighbors',
  'get_community',
  'god_nodes',
  'graph_stats',
  'shortest_path',
  'import_cycles',
  'list_prs',
  'get_pr_impact',
  'triage_prs',
];

const MCP_RESOURCES_6 = ['Architecture Report', 'Statistics', 'Architectural Hubs', 'Unexpected connections', 'Audit', 'Questions'];

export default function CapabilitiesWorkspace({ projectId }: { projectId?: string }) {
  const [caps, setCaps] = useState<CapabilitiesDto | null>(null);
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [projectConfig, setProjectConfig] = useState<ProjectIntegrationsDto | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [copiedMcp, setCopiedMcp] = useState(false);
  const [mcpHealth, setMcpHealth] = useState<McpHealthDto | null>(null);
  const [probingMcp, setProbingMcp] = useState(false);
  const [previewCaps, setPreviewCaps] = useState<NativePreviewCapabilitiesDto | null>(null);
  const [previewFiles, setPreviewFiles] = useState<string[]>([]);
  const [selectedPreviewPath, setSelectedPreviewPath] = useState('');
  const [previewData, setPreviewData] = useState<NativeFilePreviewDto | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<Error | ApiError | null>(null);
  const [workMemory, setWorkMemory] = useState<WorkMemoryStateDto | null>(null);

  async function handleCopyMcpConfig() {
    if (!projectConfig?.ri_agent?.available) return;
    const payload = JSON.stringify(
      {
        mcpServers: {
          'ri-project': {
            command: projectConfig.ri_agent.command,
            args: projectConfig.ri_agent.args,
            cwd: projectConfig.ri_agent.cwd,
            env: projectConfig.ri_agent.env,
          },
        },
      },
      null,
      2,
    );
    try {
      await navigator.clipboard.writeText(payload);
      setCopiedMcp(true);
      setTimeout(() => setCopiedMcp(false), 2000);
    } catch {
      setCopiedMcp(false);
    }
  }

  async function handleRunMcpHealth() {
    if (!projectId || probingMcp) return;
    setProbingMcp(true);
    try {
      const res = await postMcpHealthProbe(projectId);
      setMcpHealth(res);
    } catch (e) {
      setMcpHealth({
        state: 'error',
        reason: e instanceof Error ? e.message : String(e),
        snapshot: null,
        server: null,
        tools: [],
        graph_stats: null,
      });
    } finally {
      setProbingMcp(false);
    }
  }

  async function handleRunNativePreview(pathArg?: string) {
    const target = (pathArg ?? selectedPreviewPath).trim();
    if (!projectId || !target || previewLoading) return;
    setPreviewLoading(true);
    setPreviewError(null);
    setSelectedPreviewPath(target);
    try {
      const res = await fetchNativeFilePreview(projectId, target);
      setPreviewData(res);
    } catch (e) {
      setPreviewData(null);
      setPreviewError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setPreviewLoading(false);
    }
  }

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchGraphifyCapabilities({ bypassCache: true }),
      fetchStatus({ bypassCache: true }).catch(() => null),
      projectId ? fetchProjectIntegrations(projectId) : null,
      projectId ? fetchNativePreviewCapabilities(projectId).catch(() => null) : null,
      projectId ? fetchProjectSources(projectId, '', 0).catch(() => null) : null,
      projectId ? fetchWorkMemory(projectId).catch(() => null) : null,
    ])
      .then(([c, s, config, nCaps, srcs, wMem]) => {
        if (!active) return;
        setCaps(c);
        setStatus(s);
        setProjectConfig(config);
        setPreviewCaps(nCaps);
        setWorkMemory(wMem);
        const candidates = (srcs?.files ?? [])
          .map((f) => f.path)
          .filter((p) =>
            /\.(sql|tf|hcl)$/i.test(p) ||
            /(?:^|\/)(?:pyproject\.toml|cargo\.toml|go\.mod|pom\.xml|apm\.ya?ml|\.mcp\.json|mcp\.json|mcp_config\.json|.*scip\.json)$/i.test(p),
          );
        setPreviewFiles(candidates);
        setSelectedPreviewPath(candidates[0] ?? '');
        setError(null);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [projectId]);

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Checking runtime capabilities…</span>
      </div>
    );
  }
  if (error) return <ErrorBanner error={error} />;

  const svgCap = caps?.exports.find((x) => x.format === 'svg');
  const isExtended = Boolean(svgCap?.available);
  const mcp = projectConfig?.ri_agent ?? (projectConfig?.mcp.available ? undefined : projectConfig?.mcp);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Active Runtime Profile &amp; Boundaries
            </h2>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Live capabilities for the selected RI workspace.
            </p>
          </div>
          <StatusBadge status={isExtended ? 'AVAILABLE' : 'CORE PROFILE'} />
        </div>

          <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-xs sm:grid-cols-3">
          <div>
            <dt className="text-slate-500 dark:text-slate-400">Active Runtime Profile</dt>
            <dd className="font-semibold text-slate-900 dark:text-slate-100">
              {isExtended ? 'Extended (full exports & local agent tools)' : 'Core (standard offline engine)'}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500 dark:text-slate-400">Repository Connected</dt>
            <dd className="text-slate-800 dark:text-slate-200">
              {caps?.corpus_bound ? 'Yes' : 'No repository selected'}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500 dark:text-slate-400">Change Preview Mode</dt>
            <dd className="text-slate-800 dark:text-slate-200">
              Read-only check before commit
            </dd>
          </div>
        </dl>
        <details className="text-[11px] text-slate-600 dark:text-slate-400">
          <summary className="cursor-pointer select-none hover:underline">Technical contract details</summary>
          <p className="mt-1 font-mono">
            Repository: {status?.corpus_id ?? 'unbound'} · preview={caps?.incremental_preview ?? 'verified_against_forced'}
          </p>
        </details>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Authoritative RI Service Capabilities
          </h3>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Managed directly by Resilient Intelligence with snapshot isolation, provenance, and durable persistence.
          </p>
          <ul className="space-y-2 text-xs text-slate-700 dark:text-slate-300">
            <li><strong>Temporal Evidence &amp; Belief Engine:</strong> Tracks source-scoped facts, explicit dependencies, alternative support, bitemporal history, and targeted revalidation.</li>
            <li><strong>Durable Research Receipts:</strong> Snapshot-bound comparison metrics distinguishing current, historical, and no-op control runs.</li>
            <li><strong>Work Memory:</strong> Non-authoritative saved Q&amp;A notes and corrections stored separately from beliefs.</li>
            <li><strong>Managed Source Watcher:</strong> Opt-in polling check configured from <Link href="/changes" prefetch={false} className="font-medium text-blue-700 hover:underline dark:text-blue-300">Changes</Link>.</li>
          </ul>
          <details className="text-xs text-slate-600 dark:text-slate-300 pt-1">
            <summary className="cursor-pointer select-none font-medium text-slate-800 dark:text-slate-100">
              Underlying extraction library capabilities ({caps?.operations.length ?? 14} queries · {caps?.exports.filter((e) => e.available).length ?? 0}/{caps?.exports.length ?? 9} exports)
            </summary>
            <div className="mt-2 space-y-1.5 text-[11px]">
              <p><strong>Structural queries:</strong> <span className="font-mono">{caps?.operations.join(', ')}</span></p>
              <p><strong>Export generators:</strong> <span className="font-mono">{caps?.exports.map((e) => `${e.format}(${e.available ? 'on' : 'off'})`).join(', ')}</span></p>
              <p>Note: Upstream library features are exposed through RI adapters and never bypass snapshot checks or rewrite the RI ledger.</p>
            </div>
          </details>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              RI Agent Interface (Local MCP)
            </h3>
            <StatusBadge status={(mcp ? mcp.available : isExtended) ? 'AVAILABLE' : 'UNAVAILABLE'} />
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Use ri_snapshot and ri_context over local STDIO while RI is running. The structural probe below checks a separate read-only adapter.
          </p>
          <details className="text-xs text-slate-600 dark:text-slate-300">
            <summary className="cursor-pointer select-none font-medium text-slate-800 dark:text-slate-100">
              Structural probe tools ({MCP_TOOLS_13.length}) &amp; resources ({MCP_RESOURCES_6.length})
            </summary>
            <div className="mt-1.5 space-y-1 font-mono text-[11px]">
              <div>{MCP_TOOLS_13.join(', ')}</div>
              <div className="pt-1 text-slate-500 dark:text-slate-400">{MCP_RESOURCES_6.join(', ')}</div>
            </div>
          </details>
          {mcp ? (
            mcp.available ? <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Snapshot {mcp.snapshot?.snapshot_sequence}. Restart the client after a project refresh.
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={probingMcp}
                    onClick={() => { void handleRunMcpHealth(); }}
                    className="ri-btn-primary !py-1 !px-2.5 !text-[11px]"
                  >
                    {probingMcp ? 'Verifying MCP…' : 'Verify structural MCP'}
                  </button>
                  <button
                    type="button"
                    onClick={() => { void handleCopyMcpConfig(); }}
                    className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  >
                    {copiedMcp ? 'Copied MCP JSON' : 'Copy MCP JSON'}
                  </button>
                  <Link
                    href="/exports"
                    prefetch={false}
                    className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-blue-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-blue-300"
                  >
                    Exports &amp; Reports →
                  </Link>
                </div>
              </div>
              {mcpHealth && (
                <div className="rounded border border-slate-200 bg-slate-50 p-3 text-xs space-y-1.5 dark:border-slate-800 dark:bg-slate-950">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={mcpHealth.state === 'ready' ? 'ONLINE' : mcpHealth.state === 'stale' ? 'STALE' : 'PENDING'} />
                    <span className="font-semibold text-slate-800 dark:text-slate-100">
                      MCP Probe: {mcpHealth.state}
                    </span>
                    {mcpHealth.server && (
                      <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                        Local structural analysis service
                      </span>
                    )}
                    {mcpHealth.tools && mcpHealth.tools.length > 0 && (
                      <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-mono text-[11px] text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
                        {mcpHealth.tools.length} tools verified
                      </span>
                    )}
                  </div>
                  {mcpHealth.reason && <p className="text-slate-600 dark:text-slate-300">{mcpHealth.reason}</p>}
                  {mcpHealth.graph_stats && (typeof mcpHealth.graph_stats === 'string' ? mcpHealth.graph_stats.trim().length > 0 : Object.keys(mcpHealth.graph_stats).length > 0) && (
                    <div className="space-y-1">
                      <p className="text-[11px] font-medium text-slate-600 dark:text-slate-400">
                        Committed raw graph statistics (MCP raw graph, distinct from clustered Explore presentation):
                      </p>
                      <pre className="overflow-x-auto whitespace-pre-wrap rounded border border-slate-200 bg-white p-2 font-mono text-[11px] leading-relaxed text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
                        {typeof mcpHealth.graph_stats === 'string'
                          ? mcpHealth.graph_stats.trim()
                          : JSON.stringify(mcpHealth.graph_stats, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>
              )}
              <details className="text-xs text-slate-600 dark:text-slate-300">
                <summary className="cursor-pointer select-none font-medium text-slate-800 dark:text-slate-100">
                  Connection configuration JSON
                </summary>
                <pre
                  tabIndex={0}
                  aria-label="MCP server JSON configuration"
                  className="mt-2 overflow-x-auto rounded border border-slate-200 bg-slate-50 p-2.5 font-mono text-[11px] text-slate-800 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200"
                >
                  {JSON.stringify({ mcpServers: { 'ri-project': { command: mcp.command, args: mcp.args, cwd: mcp.cwd, env: mcp.env } } }, null, 2)}
                </pre>
              </details>
            </div> : <p className="text-sm text-slate-600 dark:text-slate-400">{mcp.reason}</p>
          ) : <p>Select an indexed repository to configure the RI Agent Interface.</p>}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Source Watcher (CLI &amp; Managed)
            </h3>
            <StatusBadge status="OPTIONAL" />
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Configure automatic change detection on{' '}
            <Link href="/changes" prefetch={false} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
              Changes
            </Link>
            . Background watching never overwrites committed beliefs without a full Source Analysis pass.
          </p>
          
        </section>

        <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Documented Scope Boundaries &amp; Native Parsers
          </h3>
          <ul className="space-y-1.5 text-xs text-slate-600 dark:text-slate-300">
            <li>
              <strong>PDF Text Extraction (<code>pypdf</code> in Extended):</strong> Extracts text only — <em>not</em> complete semantic graph ingestion into RI assertions.
            </li>
            <li>
              <strong>SQL, Config, Manifest &amp; SCIP Previews:</strong>{' '}
              {previewCaps
                ? `SQL=${previewCaps.sql ? 'on' : 'off'}, HCL=${previewCaps.terraform ? 'on' : 'off'}, Manifests=${previewCaps.manifest ? 'on' : 'off'}, MCP=${previewCaps.mcp_config ? 'on' : 'off'}, SCIP=${previewCaps.scip ? 'on' : 'off'}, PDF=${previewCaps.pdf ? 'on' : 'off'}`
                : 'Extended/Core file-scoped previews'}{' '}
              — isolated single-file preview only, never promoted into authoritative RI beliefs. (Standalone <span className="font-mono">pypdf</span> text extraction is qualified natively; managed project imports filter to CODE &amp; DOCUMENT files.)
            </li>
            <li>
              <strong>Not included in local offline profile:</strong> Word (<span className="font-mono">python-docx</span>), Excel (<span className="font-mono">openpyxl</span>), Whisper audio (<span className="font-mono">faster-whisper</span>/<span className="font-mono">yt-dlp</span>), external cloud LLM SDKs, Neo4j/FalkorDB drivers, and authenticated GitHub PR writes remain excluded or disabled locally.
            </li>
            <li>
              <strong>Local-First Execution:</strong> Deterministic graph retrieval runs completely offline; optional local Ollama inference runs exclusively on <code>127.0.0.1</code> when configured.
              
            </li>
            <li>
              <strong>Clustering Fallback:</strong> Uses Louvain fallback unless optional Leiden package/shape requirements are met.
            </li>
          </ul>
        </div>
      </div>

      {/* P3 Bounded Native File Preview (SQL / HCL / Manifest / MCP / SCIP) */}
      {projectId && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Native File Preview (SQL, Terraform, Manifests, MCP Config, SCIP JSON)
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Inspects one managed file (<span className="font-mono">.sql</span>, <span className="font-mono">.tf/.hcl</span>,{' '}
                <span className="font-mono">pyproject.toml/Cargo.toml/go.mod</span>, <span className="font-mono">.mcp.json</span>, or{' '}
                <span className="font-mono">*.scip.json</span>) in an isolated subprocess without mutating canonical beliefs.
              </p>
            </div>
            {previewCaps && (
              <div className="flex items-center gap-2 text-xs">
                <StatusBadge status={previewCaps.manifest || previewCaps.sql || previewCaps.pdf ? 'AVAILABLE' : 'UNAVAILABLE'} />
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            {previewFiles.length > 0 ? (
              <select
                id="native-preview-file"
                name="native_preview_file"
                aria-label="Select native preview file"
                value={selectedPreviewPath}
                onChange={(e) => setSelectedPreviewPath(e.target.value)}
                className="min-w-64 rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              >
                {previewFiles.map((f) => (
                  <option key={f} value={f}>{f}</option>
                ))}
              </select>
            ) : (
              <input
                id="native-preview-path"
                name="native_preview_path"
                type="text"
                value={selectedPreviewPath}
                onChange={(e) => setSelectedPreviewPath(e.target.value)}
                placeholder="e.g. pyproject.toml, schema.sql, main.tf"
                aria-label="Native preview file path"
                className="min-w-64 rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            )}
            <button
              type="button"
              disabled={previewLoading || !selectedPreviewPath.trim()}
              onClick={() => { void handleRunNativePreview(); }}
              className="ri-btn-secondary !py-1.5 !px-3 !text-xs"
            >
              {previewLoading ? 'Parsing…' : 'Run file preview'}
            </button>
          </div>

          {previewError && <ErrorBanner error={previewError} />}

          {previewData && (
            <div className="space-y-3 rounded border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono font-semibold text-slate-800 dark:text-slate-100">
                  {previewData.source_path} ({previewData.language})
                </span>
                <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                  {previewData.nodes.length} nodes · {previewData.edges.length} edges · sha256 {previewData.source_sha256.slice(0, 14)}
                </span>
              </div>
              {previewData.note && (
                <p className="rounded border border-amber-200 bg-amber-50/70 px-2.5 py-1.5 text-[11px] text-amber-900 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
                  {previewData.note}
                </p>
              )}
              {previewData.text_preview !== undefined && previewData.text_preview !== null ? (
                <pre className="max-h-64 overflow-auto rounded border border-slate-200 bg-white p-3 font-mono text-[11px] text-slate-800 whitespace-pre-wrap dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200">
                  {previewData.text_preview || '(PDF contains no extractable text stream)'}
                </pre>
              ) : previewData.edges.length > 0 ? (
                <div className="max-h-56 overflow-auto rounded border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
                  <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 dark:bg-slate-800/60">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left font-medium">Source</th>
                        <th className="px-2.5 py-1.5 text-left font-medium">Relation</th>
                        <th className="px-2.5 py-1.5 text-left font-medium">Target</th>
                        <th className="px-2.5 py-1.5 text-left font-medium">Location</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {previewData.edges.map((ed, idx) => (
                        <tr key={idx}>
                          <td className="px-2.5 py-1.5 font-mono">{String(ed.source ?? '')}</td>
                          <td className="px-2.5 py-1.5 font-mono text-blue-700 dark:text-blue-300">{String(ed.relation ?? '')}</td>
                          <td className="px-2.5 py-1.5 font-mono">{String(ed.target ?? '')}</td>
                          <td className="px-2.5 py-1.5 font-mono text-slate-500">{String(ed.source_location ?? '—')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-slate-600 dark:text-slate-400">
                  No directed edges returned ({previewData.nodes.length} nodes found).
                </p>
              )}
            </div>
          )}
        </section>
      )}

      {/* P4 Graphify Work Memory & Lessons Reflection */}
      {projectId && (
        <section id="work-memory" className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Work Memory &amp; Lessons
              </h3>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                {workMemory?.non_authoritative_note
                  ? formatRiTerm(workMemory.non_authoritative_note)
                  : 'Saved Q&A notes and factual corrections captured from Ask RI — kept strictly separate from authoritative RI beliefs.'}
              </p>
            </div>
            <Link href="/ask" prefetch={false} className="text-xs font-medium text-blue-700 hover:underline dark:text-blue-300">
              Ask RI &amp; Save Memory →
            </Link>
          </div>
          {workMemory ? (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                {[
                  ['Saved Q&A Docs', workMemory.memory_count],
                  ['Preferred Nodes', workMemory.preferred.length],
                  ['Tentative Nodes', workMemory.tentative.length],
                  ['Contested', workMemory.contested.length],
                  ['Dead Ends / Fixes', workMemory.dead_ends.length + workMemory.corrections.length],
                ].map(([label, count]) => (
                  <div key={String(label)} className="rounded border border-slate-200 bg-slate-50 p-2.5 dark:border-slate-800 dark:bg-slate-950">
                    <div className="text-[11px] text-slate-500 dark:text-slate-400">{label}</div>
                    <div className="mt-0.5 font-mono text-base font-semibold text-slate-900 dark:text-slate-100">{count}</div>
                  </div>
                ))}
              </div>
              {workMemory.lessons_markdown && (
                <details className="rounded border border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-950">
                  <summary className="cursor-pointer px-3 py-2 font-medium text-slate-700 dark:text-slate-200">
                    Reflected LESSONS.md ({workMemory.records.length} memory {workMemory.records.length === 1 ? 'record' : 'records'})
                  </summary>
                  <pre tabIndex={0} aria-label="Reflected LESSONS.md preview" className="max-h-64 overflow-auto border-t border-slate-200 p-3 font-mono text-xs text-slate-700 whitespace-pre-wrap dark:border-slate-800 dark:text-slate-300">
                    {workMemory.lessons_markdown}
                  </pre>
                </details>
              )}
            </div>
          ) : (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Index the active project and save feedback on Ask RI to populate Work Memory reflection lessons.
            </p>
          )}
        </section>
      )}
    </div>
  );
}

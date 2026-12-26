'use client';
import { useOriginFreshness } from '@/lib/api/useOriginFreshness';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import {
  ApiError,
  fetchCodeGraphSummary,
  fetchGraphifyCapabilities,
  fetchPresentationText,
  postGenerateCodeGraph,
  postGraphifyExport,
} from '@/lib/api/client';
import type {
  CapabilitiesDto,
  CodeGraphSummaryDto,
  ExportArtifactDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { formatBytes, formatRiTerm } from '@/lib/utils/identifiers';

const FORMAT_DESCRIPTIONS: Record<string, { title: string; purpose: string; desc: string; offline: boolean; extNotice?: string }> = {
  'offline-html': {
    title: 'Interactive Code Graph (.html)',
    purpose: 'Shareable architecture exploration in any browser',
    desc: 'Self-contained interactive visualization with bundled renderer assets and zero internet requirement.',
    offline: true,
  },
  'offline-canvas': {
    title: 'Large-Graph Canvas (.html)',
    purpose: 'Fast viewing on large repositories',
    desc: 'Lightweight offline Canvas 2D explorer designed for smooth interaction on big codebases.',
    offline: true,
  },
  svg: {
    title: 'Vector Diagram (.svg)',
    purpose: 'Reports, papers, and slide decks',
    desc: 'Static clustered vector diagram export for offline documents and slides.',
    offline: true,
  },
  graphml: {
    title: 'GraphML Archive (.graphml)',
    purpose: 'External graph analysis tools',
    desc: 'Attributed graph interchange file compatible with Gephi, yEd, and Cytoscape.',
    offline: true,
  },
  cypher: {
    title: 'Cypher Statements (.txt)',
    purpose: 'Graph database import',
    desc: 'Neo4j / Cypher statements generated from the committed repository graph.',
    offline: true,
  },
  wiki: {
    title: 'Documentation Wiki (.zip)',
    purpose: 'Offline browsable module reference',
    desc: 'Structured Markdown and HTML wiki pages grouped by community and file.',
    offline: true,
  },
  obsidian: {
    title: 'Obsidian Vault (.zip)',
    purpose: 'Personal knowledge-base import',
    desc: 'Wikilinked Markdown vault packaged as a downloadable ZIP archive.',
    offline: true,
  },
  'callflow-html': {
    title: 'Call-Flow Bundle (.zip)',
    purpose: 'Layer flow diagrams & Mermaid sources',
    desc: 'Includes plain-text Mermaid (.mmd) diagrams plus an HTML viewer.',
    offline: false,
    extNotice: 'Plain .mmd sources work offline; the bundled HTML viewer references external assets.',
  },
  tree: {
    title: 'Tree Viewer (.html)',
    purpose: 'Hierarchical file/symbol archive',
    desc: 'Downloadable tree viewer built from the committed repository snapshot.',
    offline: false,
    extNotice: 'References external browser scripts; use the built-in Explore → File Tree tab offline.',
  },
};

export default function ExportsWorkspace() {
  const [caps, setCaps] = useState<CapabilitiesDto | null>(null);
  const [summary, setSummary] = useState<CodeGraphSummaryDto | null>(null);
  useOriginFreshness(summary?.status === 'available', setSummary);
  const [receipts, setReceipts] = useState<Record<string, ExportArtifactDto>>({});
  const [reportText, setReportText] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyFormat, setBusyFormat] = useState<string | null>(null);
  const [refreshingPres, setRefreshingPres] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);

  const loadState = useCallback(async () => {
    setLoading(true);
    try {
      const [c, s] = await Promise.all([
        fetchGraphifyCapabilities({ bypassCache: true }),
        fetchCodeGraphSummary(),
      ]);
      setCaps(c);
      setSummary(s);
      if (s.status === 'available') {
        const rep = await fetchPresentationText('GRAPH_REPORT.md', { bypassCache: true }).catch(() => s.report_markdown);
        setReportText(rep);
      } else {
        setReportText(null);
      }
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchGraphifyCapabilities({ bypassCache: true }),
      fetchCodeGraphSummary(),
    ])
      .then(async ([c, s]) => {
        if (!active) return;
        setCaps(c);
        setSummary(s);
        if (s.status === 'available') {
          const rep = await fetchPresentationText('GRAPH_REPORT.md', { bypassCache: true }).catch(() => s.report_markdown);
          if (active) setReportText(rep);
        } else {
          setReportText(null);
        }
        setError(null);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  async function handleGeneratePresentation() {
    if (refreshingPres) return;
    setRefreshingPres(true);
    setError(null);
    try {
      const updated = await postGenerateCodeGraph();
      setSummary(updated);
      setReportText(updated.report_markdown);
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setRefreshingPres(false);
    }
  }

  async function handleGenerateExport(fmt: string) {
    if (busyFormat) return;
    setBusyFormat(fmt);
    setError(null);
    try {
      const artifact = await postGraphifyExport(fmt);
      setReceipts((prev) => ({ ...prev, [fmt]: artifact }));
      markModuleComplete('exports-integrations', 'action');
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) await loadState();
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setBusyFormat(null);
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Checking export availability…</span>
      </div>
    );
  }

  const exportsList = caps?.exports ?? [];
  const presReady = summary?.status === 'available';

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Presentation &amp; Artifact Freshness
            </h2>
            {summary && <StatusBadge status={summary.status.toUpperCase()} />}
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Every export binds to the latest committed snapshot. If the repository changes before export, RI pauses generation until changes are refreshed.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          {summary?.status === 'stale' ? (
            <Link
              href="/changes"
              className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
            >
              Reconcile Source Changes →
            </Link>
          ) : (
            <button
              type="button"
              disabled={refreshingPres || summary?.status === 'uninitialized'}
              onClick={() => { void handleGeneratePresentation(); }}
              className="rounded-md bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {refreshingPres ? 'Generating Presentation…' : 'Generate / Refresh Presentation'}
            </button>
          )}
        </div>
      </div>

      {error && <ErrorBanner error={error} onRetry={() => { void loadState(); }} />}

      {summary?.status === 'uninitialized' && (
        <EmptyState
          heading="No bound corpus initialized"
          body="Index a repository on Projects (/) or run Revalidate before generating reports and exports."
        />
      )}

      {!presReady && summary?.status !== 'uninitialized' && (
        <div role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
          Clustered presentation must be up to date before generating exports. {summary?.message}
        </div>
      )}

      {exportsList.length > 0 && (() => {
        const offlineCaps = exportsList.filter((c) => (FORMAT_DESCRIPTIONS[c.format]?.offline ?? true));
        const onlineCaps = exportsList.filter((c) => !(FORMAT_DESCRIPTIONS[c.format]?.offline ?? true));
        const renderCard = (cap: (typeof exportsList)[number]) => {
          const meta = FORMAT_DESCRIPTIONS[cap.format] ?? {
            title: cap.format,
            purpose: 'Repository export',
            desc: 'Snapshot-bound export artifact.',
            offline: true,
          };
          const rec = presReady ? receipts[cap.format] : undefined;
          const isBusy = busyFormat === cap.format;
          return (
            <div
              key={cap.format}
              className="ri-surface flex flex-col justify-between p-4 space-y-3"
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{meta.title}</h3>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {!meta.offline && <StatusBadge status="REQUIRES INTERNET" />}
                    <StatusBadge
                      status={cap.available ? (rec ? 'READY' : 'AVAILABLE') : 'UNAVAILABLE'}
                    />
                  </div>
                </div>
                <p className="text-xs font-medium text-slate-700 dark:text-slate-200">{meta.purpose}</p>
                <p className="text-xs text-slate-600 dark:text-slate-400">{meta.desc}</p>
                {meta.extNotice && (
                  <p className="text-[11px] text-amber-800 dark:text-amber-300">{meta.extNotice}</p>
                )}
                {!cap.available && cap.reason && (
                  <p className="ri-surface-subtle px-2.5 py-1.5 text-xs text-slate-600 dark:text-slate-300">
                    {cap.reason}
                  </p>
                )}
              </div>

              {rec && (
                <details className="ri-surface-subtle bg-emerald-50/70 p-2.5 text-xs text-slate-800 dark:bg-emerald-950/30 dark:text-slate-200">
                  <summary className="cursor-pointer select-none font-medium">
                    Generated {rec.filename} ({formatBytes(rec.bytes)}) · Snapshot #{rec.snapshot.snapshot_sequence}
                  </summary>
                  <div className="mt-1.5 space-y-0.5 font-mono text-[11px]">
                    <div className="break-all">sha256: {rec.sha256}</div>
                    <div>offline_safe: {String(!rec.external_browser_assets)}</div>
                  </div>
                </details>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={!cap.available || !presReady || Boolean(busyFormat)}
                  onClick={() => { void handleGenerateExport(cap.format); }}
                  className="ri-btn-secondary !py-1.5 !px-3 !text-xs"
                >
                  {isBusy ? 'Generating…' : rec ? 'Regenerate' : 'Generate'}
                </button>
                {rec && (
                  <a
                    href={rec.url}
                    download={rec.filename}
                    className="ri-btn-primary !py-1.5 !px-3 !text-xs"
                  >
                    <Download size={13} /> Download
                  </a>
                )}
              </div>
            </div>
          );
        };
        return (
          <div className="space-y-5">
            <section className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                  Offline-Ready Exports ({offlineCaps.length})
                </h2>
                <span className="text-xs text-emerald-700 dark:text-emerald-400">Zero external CDN calls</span>
              </div>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {offlineCaps.map(renderCard)}
              </div>
            </section>
            {onlineCaps.length > 0 && (
              <details className="ri-surface p-4">
                <summary className="cursor-pointer select-none text-sm font-semibold text-slate-800 dark:text-slate-100">
                  Legacy formats requiring internet assets ({onlineCaps.length})
                </summary>
                <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
                  {onlineCaps.map(renderCard)}
                </div>
              </details>
            )}
          </div>
        );
      })()}

      {presReady && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Committed Presentation Artifacts &amp; Architecture Report
              </h3>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Snapshot-bound files ready for offline review and archiving.
              </p>
            </div>
            <div className="flex flex-wrap gap-2 text-xs">
              <a
                href="/api/presentation/GRAPH_REPORT.md"
                download="GRAPH_REPORT.md"
                className="rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                Architecture Report (.md)
              </a>
              <a
                href="/api/presentation/graph.json"
                download="graph.json"
                className="rounded border border-slate-300 px-2.5 py-1 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                Graph Data (.json)
              </a>
              <a
                href="/api/presentation/graph.html"
                download="graph.html"
                className="rounded border border-amber-300 px-2.5 py-1 text-amber-800 hover:bg-amber-50 dark:border-amber-800 dark:text-amber-300"
              >
                Legacy Viewer (Requires Internet)
              </a>
            </div>
          </div>

          {reportText ? (
            <pre
              tabIndex={0}
              aria-label="Architecture report preview"
              className="max-h-80 overflow-auto whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300"
            >
              {formatRiTerm(reportText)}
            </pre>
          ) : (
            <p className="text-xs text-slate-500">GRAPH_REPORT.md not returned for this snapshot.</p>
          )}
        </div>
      )}
    </div>
  );
}

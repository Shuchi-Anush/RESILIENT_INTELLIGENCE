'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import {
  ApiError,
  fetchAssertions,
  fetchCodeGraphSummary,
  fetchGraphifyCapabilities,
  fetchStatus,
  postGenerateCodeGraph,
} from '@/lib/api/client';
import type {
  AssertionModelDto,
  CapabilitiesDto,
  CodeGraphSummaryDto,
  StatusResponseDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import StatusBadge from '@/components/ui/StatusBadge';
import BootstrapPanel from '@/features/revalidation/BootstrapPanel';
import SituationKPIs from './SituationKPIs';
import DerivedBeliefOverviewPanel from './DerivedBeliefOverviewPanel';
import StaleReviewQueue from './StaleReviewQueue';
import BindingBanner from './BindingBanner';

interface SourceFileRow {
  sourceFile: string;
  totalAssertions: number;
  components: number;
  dependencies: number;
}

function summarizeSourceInventory(assertions: AssertionModelDto[]): SourceFileRow[] {
  const map = new Map<string, SourceFileRow>();
  for (const a of assertions) {
    const file = a.source_file || '(unattributed)';
    const cur = map.get(file) ?? {
      sourceFile: file,
      totalAssertions: 0,
      components: 0,
      dependencies: 0,
    };
    cur.totalAssertions += 1;
    if (a.kind === 'component') cur.components += 1;
    else if (a.kind === 'dependency') cur.dependencies += 1;
    map.set(file, cur);
  }
  return Array.from(map.values()).sort((a, b) => a.sourceFile.localeCompare(b.sourceFile));
}

export default function OverviewWorkspace() {
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [caps, setCaps] = useState<CapabilitiesDto | null>(null);
  const [graphSummary, setGraphSummary] = useState<CodeGraphSummaryDto | null>(null);
  const [assertions, setAssertions] = useState<AssertionModelDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [generatingGraph, setGeneratingGraph] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    try {
      const [st, cp, cg, asrt] = await Promise.all([
        fetchStatus({ bypassCache: true }),
        fetchGraphifyCapabilities({ bypassCache: true }).catch(() => null),
        fetchCodeGraphSummary().catch(() => null),
        fetchAssertions(undefined, undefined, { bypassCache: true }).catch(() => [] as AssertionModelDto[]),
      ]);
      setStatus(st);
      setCaps(cp);
      setGraphSummary(cg);
      setAssertions(asrt);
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
      fetchStatus({ bypassCache: true }),
      fetchGraphifyCapabilities({ bypassCache: true }).catch(() => null),
      fetchCodeGraphSummary().catch(() => null),
      fetchAssertions(undefined, undefined, { bypassCache: true }).catch(() => [] as AssertionModelDto[]),
    ])
      .then(([st, cp, cg, asrt]) => {
        if (!active) return;
        setStatus(st);
        setCaps(cp);
        setGraphSummary(cg);
        setAssertions(asrt);
        setError(null);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [refreshToken]);

  async function handleGenerateGraphNow() {
    if (generatingGraph) return;
    setGeneratingGraph(true);
    try {
      const updated = await postGenerateCodeGraph();
      setGraphSummary(updated);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setGeneratingGraph(false);
    }
  }

  const isBound = Boolean(status && status.status !== 'UNINITIALIZED');
  const svgCap = caps?.exports.find((e) => e.format === 'svg');
  const profileLabel = svgCap?.available
    ? 'Extended profile (vector SVG + native extras)'
    : caps
      ? 'Core profile (standard offline engine)'
      : 'Unknown';
  const inventory = summarizeSourceInventory(assertions);

  return (
    <div className="space-y-6" key={refreshToken}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">
            Codebase Intelligence Overview
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Bound corpus status, graph presentation availability, derived knowledge health, and source inventory.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setRefreshToken((n) => n + 1)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          Refresh Overview
        </button>
      </div>

      {loading && (
        <div className="flex items-center gap-2 py-2">
          <LoadingSpinner />
          <span className="text-sm text-slate-500 dark:text-slate-400">Loading workspace state…</span>
        </div>
      )}

      {error && <ErrorBanner error={error} onRetry={() => { void loadOverview(); }} />}

      <BindingBanner />

      {status?.status === 'UNINITIALIZED' && (
        <div className="rounded-lg border border-blue-200 bg-blue-50/40 p-1 dark:border-blue-900 dark:bg-blue-950/20">
          <BootstrapPanel onSuccess={() => setRefreshToken((n) => n + 1)} />
        </div>
      )}

      {isBound && (
        <>
          <SituationKPIs />

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                  Runtime &amp; Graph Availability
                </h2>
                {graphSummary && <StatusBadge status={graphSummary.status} />}
              </div>
              <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 text-xs">
                <dt className="text-slate-500 dark:text-slate-400">Runtime Profile</dt>
                <dd className="font-medium text-slate-800 dark:text-slate-200">{profileLabel}</dd>
                <dt className="text-slate-500 dark:text-slate-400">Storage Backend</dt>
                <dd className="text-slate-700 dark:text-slate-300">
                  {status?.db_path === 'postgresql' ? 'PostgreSQL (dedicated URL)' : 'SQLite'} · cache {status?.cache_backend ?? 'disabled'}
                </dd>
                <dt className="text-slate-500 dark:text-slate-400">Code Graph</dt>
                <dd className="text-slate-700 dark:text-slate-300">
                  {graphSummary?.status === 'available'
                    ? `${graphSummary.node_count} nodes · ${graphSummary.edge_count} edges · ${graphSummary.community_count} communities`
                    : graphSummary?.message ?? 'Presentation not yet generated'}
                </dd>
                <dt className="text-slate-500 dark:text-slate-400">Last Commit Time</dt>
                <dd className="font-mono text-slate-700 dark:text-slate-300">
                  {status?.last_system_time ?? 'Not recorded'}
                </dd>
              </dl>
              <div className="flex flex-wrap gap-2 pt-1">
                {graphSummary?.status === 'available' ? (
                  <Link
                    href="/code-graph"
                    className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 dark:bg-slate-100 dark:text-slate-900 dark:hover:bg-slate-200"
                  >
                    Explore Code Graph
                  </Link>
                ) : graphSummary?.status === 'stale' ? (
                  <Link
                    href="/revalidate"
                    className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
                  >
                    Reconcile Stale Changes →
                  </Link>
                ) : (
                  <button
                    type="button"
                    disabled={generatingGraph}
                    onClick={() => { void handleGenerateGraphNow(); }}
                    className="rounded-md bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                  >
                    {generatingGraph ? 'Generating Graph & Canvas…' : 'Generate Code Graph'}
                  </button>
                )}
                <Link
                  href="/revalidate"
                  className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
                >
                  Check Changes / Revalidate
                </Link>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">
                  Bound Source Inventory ({inventory.length} source files with assertions)
                </h2>
                <Link href="/evidence" className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400">
                  Browse All Assertions →
                </Link>
              </div>
              {inventory.length === 0 ? (
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  No committed file assertions recorded in the current snapshot.
                </p>
              ) : (
                <div className="max-h-52 overflow-y-auto rounded border border-slate-100 dark:border-slate-800">
                  <table className="min-w-full divide-y divide-slate-100 text-xs dark:divide-slate-800">
                    <thead className="bg-slate-50 dark:bg-slate-800/70">
                      <tr>
                        <th className="px-3 py-1.5 text-left font-medium text-slate-600 dark:text-slate-300">Source File</th>
                        <th className="px-3 py-1.5 text-right font-medium text-slate-600 dark:text-slate-300">Components</th>
                        <th className="px-3 py-1.5 text-right font-medium text-slate-600 dark:text-slate-300">Deps</th>
                        <th className="px-3 py-1.5 text-right font-medium text-slate-600 dark:text-slate-300">Total</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {inventory.map((row) => (
                        <tr key={row.sourceFile} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                          <td className="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300">
                            <Link
                              href={`/evidence?source_file=${encodeURIComponent(row.sourceFile)}`}
                              className="hover:text-blue-600 hover:underline dark:hover:text-blue-400"
                            >
                              {row.sourceFile}
                            </Link>
                          </td>
                          <td className="px-3 py-1.5 text-right text-slate-600 dark:text-slate-400">{row.components}</td>
                          <td className="px-3 py-1.5 text-right text-slate-600 dark:text-slate-400">{row.dependencies}</td>
                          <td className="px-3 py-1.5 text-right font-medium text-slate-800 dark:text-slate-200">{row.totalAssertions}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          <div className="space-y-2">
            <h2 className="text-base font-semibold text-slate-800 dark:text-slate-100">
              Derived Beliefs (Research State vs. Storage Status)
            </h2>
            <DerivedBeliefOverviewPanel />
          </div>

          <div className="space-y-2">
            <h2 className="text-base font-semibold text-slate-800 dark:text-slate-100">
              Stale Review Queue
            </h2>
            <StaleReviewQueue />
          </div>
        </>
      )}
    </div>
  );
}

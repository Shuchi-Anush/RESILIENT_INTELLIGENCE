'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  ApiError,
  fetchCodeGraphSummary,
  fetchGraphifyCapabilities,
  fetchStatus,
} from '@/lib/api/client';
import type {
  CapabilitiesDto,
  CodeGraphSummaryDto,
  StatusResponseDto,
} from '@/lib/api/types';
import StatusBadge from '@/components/ui/StatusBadge';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import ContractLockSummary from './ContractLockSummary';
import { formatTimestampLocal } from '@/lib/utils/identifiers';

export default function BackendStorageCard() {
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [caps, setCaps] = useState<CapabilitiesDto | null>(null);
  const [cgSummary, setCgSummary] = useState<CodeGraphSummaryDto | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  async function loadDiagnostics(bypass = false) {
    const [s, cp, cg] = await Promise.all([
      fetchStatus({ bypassCache: bypass }),
      fetchGraphifyCapabilities({ bypassCache: bypass }).catch(() => null),
      fetchCodeGraphSummary().catch(() => null),
    ]);
    setStatus(s);
    setCaps(cp);
    setCgSummary(cg);
    setError(null);
  }

  async function handleBypassRefresh() {
    setRefreshing(true);
    try {
      await loadDiagnostics(true);
    } catch (e: unknown) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchStatus({ bypassCache: false }),
      fetchGraphifyCapabilities({ bypassCache: false }).catch(() => null),
      fetchCodeGraphSummary().catch(() => null),
    ])
      .then(([s, cp, cg]) => {
        if (!active) return;
        setStatus(s);
        setCaps(cp);
        setCgSummary(cg);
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

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-4">
        <LoadingSpinner />
        <span className="text-sm text-slate-600 dark:text-slate-300">Checking system health…</span>
      </div>
    );
  }
  if (error) {
    return (
      <div className="space-y-3">
        <ErrorBanner error={error} onRetry={() => { void handleBypassRefresh(); }} />
        <div className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-700 space-y-1 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200">
          <p className="font-semibold">Suggested recovery</p>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Verify the local RI workspace service is running on loopback, then click Retry. If a refresh was interrupted, reopen the repository on Overview and run Refresh index.
          </p>
        </div>
      </div>
    );
  }
  if (!status) return null;

  const svgAvailable = caps?.exports.find((e) => e.format === 'svg')?.available ?? false;
  const lastUpdated = formatTimestampLocal(status.last_system_time);
  const isHealthy = !status.degraded && !status.derived_error && !status.derived_pending && status.status !== 'OFFLINE';

  return (
    <div className="space-y-4">
      {/* Executive Health Summary */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Workspace Health Summary
              </h2>
              <StatusBadge status={isHealthy ? 'ONLINE' : status.degraded ? 'DEGRADED' : 'PENDING'} />
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {status.status === 'UNINITIALIZED'
                ? 'No repository is currently selected or indexed. Open a repository on Overview to start.'
                : isHealthy
                  ? 'Storage is reachable, no revalidation jobs are pending, and the repository ledger is ready for inspection.'
                  : status.derived_error
                    ? 'A derived-belief check reported an error. Inspect the Recovery section below before trusting downstream views.'
                    : status.derived_pending
                      ? 'Evidence was committed and derived beliefs are waiting to finish re-evaluation.'
                      : 'The workspace is running in a degraded state. Review troubleshooting guidance below.'}
            </p>
          </div>
          <button
            type="button"
            disabled={refreshing}
            onClick={() => { void handleBypassRefresh(); }}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            {refreshing ? 'Rechecking…' : 'Recheck health'}
          </button>
        </div>

        {/* 5 Organized Categories: Health, Freshness, Persistence, Resources, Recovery */}
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 space-y-1.5 dark:border-slate-800 dark:bg-slate-950/60">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Health</h3>
            <div className="flex items-center gap-2 text-sm font-medium text-slate-900 dark:text-slate-100">
              <StatusBadge status={status.status} />
              <span>{status.degraded ? 'Degraded' : 'Normal operation'}</span>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {status.degraded_reason || 'No active engine errors or degraded warnings.'}
            </p>
          </div>

          <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 space-y-1.5 dark:border-slate-800 dark:bg-slate-950/60">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Freshness</h3>
            <div className="flex items-center gap-2 text-sm font-medium text-slate-900 dark:text-slate-100">
              <StatusBadge status={cgSummary ? cgSummary.status.toUpperCase() : 'UNKNOWN'} />
              <span className="tabular-nums text-xs">
                {cgSummary?.status === 'available'
                  ? `${cgSummary.node_count} nodes · ${cgSummary.edge_count} edges`
                  : 'Presentation not ready'}
              </span>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {status.last_system_time
                ? `Last update: ${lastUpdated.local}`
                : 'No committed snapshot recorded yet.'}
            </p>
          </div>

          <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 space-y-1.5 dark:border-slate-800 dark:bg-slate-950/60">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Persistence</h3>
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
              {status.db_path === 'postgresql' ? 'PostgreSQL database' : 'Local SQLite ledger'}
            </p>
            <p className="text-xs tabular-nums text-slate-600 dark:text-slate-300">
              {status.total_assertions} canonical assertions · {status.total_beliefs} current beliefs (base + derived)
            </p>
          </div>

          <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 space-y-1.5 dark:border-slate-800 dark:bg-slate-950/60">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Resources &amp; Cache</h3>
            <div className="flex items-center gap-2 text-xs">
              <StatusBadge status={status.cache_backend ?? 'disabled'} />
              <span className="font-medium text-slate-800 dark:text-slate-100">
                {caps ? (svgAvailable ? 'Extended profile' : 'Core profile') : 'Profile unknown'}
              </span>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {status.cache_backend === 'redis'
                ? 'Projection cache is active and automatically bypassed during pending updates.'
                : status.cache_backend === 'unavailable_fallback'
                  ? 'Cache unreachable — serving safe direct ledger reads automatically.'
                  : 'Cache disabled; all reads come straight from the committed ledger (ideal for benchmarking).'}
            </p>
          </div>

          <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 space-y-1.5 md:col-span-2 lg:col-span-2 dark:border-slate-800 dark:bg-slate-950/60">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Recovery &amp; Actions</h3>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              {status.derived_pending
                ? 'Pending revalidation detected. Open Changes and click Refresh Index & Reconcile to finish updating derived beliefs.'
                : status.derived_error
                  ? `Revalidation issue: ${status.derived_error}. Check Changes or Rules & Preview to retry cleanly.`
                  : cgSummary?.status === 'stale'
                    ? 'Source files changed since the last visualization build. Reconcile changes to refresh reports and exports.'
                    : 'No recovery actions required. All exports and queries use the latest committed snapshot safely.'}
            </p>
            <div className="flex flex-wrap gap-2 pt-1 text-xs font-medium">
              <Link href="/changes" prefetch={false} className="rounded border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                Open Changes →
              </Link>
              <Link href="/research" prefetch={false} className="rounded border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                Check Belief Accounting →
              </Link>
              <Link href="/settings" prefetch={false} className="rounded border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
                Local AI Settings →
              </Link>
            </div>
          </div>
        </div>

        {/* Technical Details & Recovery Metadata (Progressive Disclosure) */}
        <details className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950">
          <summary className="cursor-pointer select-none font-medium text-slate-800 dark:text-slate-100">
            Technical metadata, storage paths &amp; contract details
          </summary>
          <div className="mt-3 space-y-3">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Database identifier</dt>
                <dd className="font-mono text-slate-700 dark:text-slate-300 break-all">{status.db_path}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Last commit time (UTC)</dt>
                <dd className="font-mono text-slate-700 dark:text-slate-300">{lastUpdated.utc || 'Not yet run'}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Derived revalidation pending</dt>
                <dd className="font-mono text-slate-700 dark:text-slate-300">{String(status.derived_pending)}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Derived engine error</dt>
                <dd className="font-mono text-slate-700 dark:text-slate-300">{status.derived_error ?? 'None'}</dd>
              </div>
            </dl>

            <ContractLockSummary
              corpus_id={status.corpus_id}
              corpus_root={status.corpus_root}
              contract_version={status.contract_version}
              extractor_version={status.extractor_version}
            />

            {cgSummary && (
              <div className="rounded border border-slate-200 bg-white p-3 space-y-1 dark:border-slate-800 dark:bg-slate-900">
                <p className="font-semibold text-slate-700 dark:text-slate-200">
                  Repository Visualization &amp; Export Boundary
                </p>
                <p className="text-slate-600 dark:text-slate-300">
                  Default viewer: Self-contained offline interactive graph · Legacy raw HTML self-contained: <span className="font-mono">{String(cgSummary.external_audit.is_raw_html_self_contained)}</span> · Pre-generated offline canvas on disk: <span className="font-mono">{String(cgSummary.external_audit.offline_html_exists)}</span>
                </p>
                {cgSummary.external_audit.external_script_urls.length > 0 && (
                  <p className="font-mono text-[11px] text-slate-500 dark:text-slate-400 break-all">
                    Legacy viewer external URL: {cgSummary.external_audit.external_script_urls.join(', ')}
                  </p>
                )}
              </div>
            )}

            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              {status.cache_backend === 'redis'
                ? 'Redis projection cache active (ri-projection-1 envelope; honors X-RI-Cache-Bypass: 1).'
                : status.cache_backend === 'unavailable_fallback'
                  ? 'Redis unreachable; live reads fall back safely to direct ledger access.'
                  : 'Redis cache disabled (RI_REDIS_ENABLED=0).'}
            </p>
          </div>
        </details>
      </section>
    </div>
  );
}

'use client';

import Link from 'next/link';
import { useEffect, useState, useCallback } from 'react';
import { FlaskConical } from 'lucide-react';
import {
  fetchDerivedBeliefs,
  fetchDerivedMetrics,
  fetchProjectResearch,
  fetchStatus,
  postDerivedReconcile,
  runProjectOperationAndWait,
  ApiError,
} from '@/lib/api/client';
import type {
  DerivedBeliefViewDto,
  EvalMetricsDto,
  ProjectResearchResponseDto,
  StatusResponseDto,
} from '@/lib/api/types';
import MetricCard from '@/components/ui/MetricCard';
import StatusBadge from '@/components/ui/StatusBadge';
import DerivedStatusCell from '@/components/ui/DerivedStatusCell';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { formatTimestampLocal } from '@/lib/utils/identifiers';

function isEvalMetrics(v: unknown): v is EvalMetricsDto {
  return Boolean(v && typeof v === 'object' && 'eligible_existing_count' in v);
}

function fmtMs(v: number | null | undefined): string {
  if (v === null || v === undefined) return 'Not instrumented';
  return `${v.toFixed(2)} ms`;
}

function formatStatusBreakdown(map: Record<string, number>): string {
  const entries = Object.entries(map).filter(([, v]) => v > 0);
  if (entries.length === 0) return 'none';
  return entries.map(([k, v]) => `${v} ${k.toLowerCase()}`).join(', ');
}

export default function ResearchComparisonView({ projectId }: { projectId?: string } = {}) {
  const [v1, setV1] = useState<ProjectResearchResponseDto | null>(null);
  const [legacyMetrics, setLegacyMetrics] = useState<EvalMetricsDto | null>(null);
  const [unavailableMsg, setUnavailableMsg] = useState<string | null>(null);
  const [unavailableError, setUnavailableError] = useState<string | null>(null);
  const [metricsPending, setMetricsPending] = useState(false);
  const [derived, setDerived] = useState<DerivedBeliefViewDto[]>([]);
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [runningComp, setRunningComp] = useState(false);

  const loadAll = useCallback(async (bypassCache = false) => {
    const opts = bypassCache ? { bypassCache: true } : undefined;
    const [dList, st] = await Promise.all([
      fetchDerivedBeliefs(undefined, opts).catch(() => [] as DerivedBeliefViewDto[]),
      fetchStatus(opts).catch(() => null),
    ]);
    let researchV1: ProjectResearchResponseDto | null = null;
    let mRaw: EvalMetricsDto | { message: string; pending_revalidation?: boolean; error?: string | null } | null = null;
    if (projectId) {
      try {
        researchV1 = await fetchProjectResearch(projectId);
      } catch (e) {
        // If project is unindexed or busy, propagate; fall back cleanly if endpoint absent (404/405).
        if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
          mRaw = await fetchDerivedMetrics(opts).catch(() => null);
        } else {
          mRaw = await fetchDerivedMetrics(opts).catch(() => null);
        }
      }
    } else {
      mRaw = await fetchDerivedMetrics(opts);
    }
    return { researchV1, mRaw, dList, st };
  }, [projectId]);

  const applyPayload = useCallback(
    (payload: Awaited<ReturnType<typeof loadAll>>) => {
      setV1(payload.researchV1);
      setDerived(payload.dList);
      setStatus(payload.st);
      if (payload.mRaw && isEvalMetrics(payload.mRaw)) {
        setLegacyMetrics(payload.mRaw);
        setUnavailableMsg(null);
        setUnavailableError(null);
        setMetricsPending(false);
      } else if (payload.mRaw) {
        setLegacyMetrics(null);
        setUnavailableMsg(payload.mRaw.message || 'No comparator run recorded yet.');
        setUnavailableError(payload.mRaw.error ?? null);
        setMetricsPending(Boolean(payload.mRaw.pending_revalidation));
      } else {
        setLegacyMetrics(null);
        setUnavailableMsg(null);
        setUnavailableError(null);
        setMetricsPending(false);
      }
      setError(null);
    },
    [],
  );

  const refresh = useCallback(() => {
    setLoading(true);
    loadAll(true)
      .then(applyPayload)
      .catch((e: unknown) => {
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => setLoading(false));
  }, [loadAll, applyPayload]);

  useEffect(() => {
    let active = true;
    loadAll(true)
      .then((res) => {
        if (active) applyPayload(res);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [loadAll, applyPayload]);

  async function handleRunComparatorPass() {
    if (runningComp) return;
    setRunningComp(true);
    setError(null);
    try {
      if (projectId) {
        await runProjectOperationAndWait(projectId, 'refresh');
      } else {
        await postDerivedReconcile({ codebase_path: status?.corpus_root ?? null });
      }
      markModuleComplete('revalidation', 'action');
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setRunningComp(false);
    }
  }

  if (loading) return <LoadingSpinner />;
  if (error) return <ErrorBanner error={error} onRetry={refresh} />;

  const derivedPending = Boolean(status?.derived_pending || metricsPending);
  const derivedError = status?.derived_error ?? unavailableError;
  const receipt = v1?.receipt ?? null;
  const receiptTime = formatTimestampLocal(receipt?.recorded_at);
  const isNoOp = Boolean(
    receipt && (!receipt.source_changed || receipt.comparison.reference_affected_existing === 0),
  );
  const isZeroDerived = Boolean(receipt && receipt.comparison.eligible_existing === 0);

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700 space-y-1 dark:border-slate-800 dark:bg-slate-900/60 dark:text-slate-300">
        <p>
          <strong>Measurement boundary:</strong> Evaluation counts compare RI&apos;s dependency-aware selector against a full comparator on identical committed evidence. Avoided rule evaluations measure reasoning workload reduction — <strong>not</strong> end-to-end latency speedup when source analysis dominates runtime.
        </p>
        <p className="text-slate-600 dark:text-slate-400">
          Historical experiments remain separate from this active repository&apos;s snapshot-bound receipts.
        </p>
      </div>

      {derivedPending && (
        <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
          <span className="font-semibold">Pending derived revalidation: </span>
          Latest evidence commit awaits derived evaluation; cached projections are withheld until evaluation completes.
        </div>
      )}

      {derivedError && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200">
          <span className="font-semibold">Derived evaluation error: </span>
          {derivedError}
        </div>
      )}

      {/* Explicit Belief Accounting (separates assertions, base beliefs, derived beliefs, and prior revisions) */}
      {v1 && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Belief &amp; Evidence Accounting
              </h2>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Exact ledger counts — assertions, base beliefs, derived beliefs, and historical revisions are reported separately so denominators are never conflated.
              </p>
            </div>
            {v1.snapshot && (
              <span className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs tabular-nums text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                Snapshot #{v1.snapshot.snapshot_sequence} · Source {v1.freshness === 'current' ? 'up to date' : v1.freshness}
              </span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <MetricCard
              label="Canonical Assertions"
              value={v1.accounting.assertions}
              subtext="Current extracted facts"
            />
            <MetricCard
              label="Base Beliefs (Latest)"
              value={v1.accounting.latest_base_beliefs}
              subtext={formatStatusBreakdown(v1.accounting.latest_base_by_status)}
            />
            <MetricCard
              label="Derived Beliefs (Latest)"
              value={v1.accounting.latest_derived_beliefs}
              subtext={formatStatusBreakdown(v1.accounting.latest_derived_by_status)}
            />
            <MetricCard
              label="Prior Revisions"
              value={v1.accounting.prior_system_revisions}
              subtext="Superseded history rows"
            />
            <MetricCard
              label="Rule Specs / Outcomes"
              value={`${v1.accounting.registered_rule_specs} / ${v1.accounting.materialized_rule_outcomes}`}
              subtext={formatStatusBreakdown(v1.accounting.derived_outcomes)}
            />
          </div>
        </section>
      )}

      {/* Snapshot-Bound Durable Comparator Receipt (4 distinct states!) */}
      {v1 ? (
        <section className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">Comparator Receipt:</span>
              <StatusBadge
                status={
                  v1.receipt_status === 'current'
                    ? 'CURRENT'
                    : v1.receipt_status === 'historical'
                      ? 'HISTORICAL'
                      : 'UNAVAILABLE'
                }
              />
              {v1.receipt_status !== 'unavailable' && (
                <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                  {v1.session_telemetry_available ? 'Observed this session' : 'Restored from durable storage'}
                </span>
              )}
              {isNoOp && (
                <StatusBadge status="NO-OP CONTROL" />
              )}
              {isZeroDerived && (
                <span className="rounded border border-slate-200 bg-slate-100 px-2 py-0.5 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                  0 derived rules eligible
                </span>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={runningComp}
                onClick={() => { void handleRunComparatorPass(); }}
                className="rounded-md bg-blue-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-800 disabled:opacity-50 dark:bg-blue-600 dark:hover:bg-blue-500"
              >
                {runningComp ? 'Refreshing & Comparing…' : 'Refresh & Compare Now'}
              </button>
              <button
                type="button"
                onClick={refresh}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Reload
              </button>
            </div>
          </div>

          {!receipt ? (
            <div className="rounded-lg border border-slate-200 bg-slate-50 px-6 py-10 text-center space-y-3 dark:border-slate-800 dark:bg-slate-900/50">
              <div className="flex justify-center text-slate-400">
                <FlaskConical size={40} strokeWidth={1.5} aria-hidden />
              </div>
              <p className="text-base font-medium text-slate-800 dark:text-slate-100">
                No snapshot-bound comparator run recorded for this repository yet
              </p>
              <p className="mx-auto max-w-xl text-sm text-slate-600 dark:text-slate-300">
                Initial indexing creates the baseline snapshot. Run a refresh after editing source files on{' '}
                <Link href="/changes" className="font-medium text-blue-700 underline dark:text-blue-300">Changes</Link>{' '}
                (or trigger a comparison pass above) to generate a durable measurement receipt. No simulated metrics are shown.
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {v1.receipt_status === 'historical' && (
                <div role="status" className="rounded-md border border-amber-300 bg-amber-50 px-4 py-2.5 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                  <strong>Historical receipt:</strong> This measurement belongs to Snapshot #{receipt.snapshot.snapshot_sequence} and no longer matches the current source or rule state. Re-run Refresh &amp; Compare to record a current receipt.
                </div>
              )}
              {isNoOp && (
                <div role="status" className="rounded-md border border-slate-300 bg-slate-50 px-4 py-2.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800/70 dark:text-slate-200">
                  <strong>No-op negative control:</strong> Source bytes did not change (or zero existing derived beliefs were affected). High avoided-work percentage here verifies zero false selections — it is <em>not</em> a speedup claim.
                </div>
              )}

              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <MetricCard
                  label="Targeted vs. Full Evals"
                  value={
                    receipt.comparison.full_comparator_executed
                      ? `${receipt.comparison.targeted_existing_evaluations} / ${receipt.comparison.full_existing_evaluations}`
                      : `${receipt.comparison.targeted_existing_evaluations} (no full ref)`
                  }
                  subtext={`Eligible: ${receipt.comparison.eligible_existing} · Selected: ${receipt.comparison.selected_existing_candidates}`}
                />
                <MetricCard
                  label="Avoided Rule Work"
                  value={
                    receipt.comparison.avoided_existing_pct != null
                      ? `${receipt.comparison.avoided_existing_pct.toFixed(1)}%`
                      : 'N/A'
                  }
                  subtext={`${receipt.comparison.avoided_existing_evaluations ?? '—'} avoided · ${receipt.comparison.added_derived} newly added`}
                />
                <MetricCard
                  label="Unaffected / Changed"
                  value={`${receipt.comparison.reference_unaffected_existing ?? '—'} / ${receipt.comparison.changed_existing}`}
                  subtext={`${receipt.comparison.invalidated_existing} newly invalidated`}
                />
                <MetricCard
                  label="Comparator Parity"
                  value={
                    receipt.comparison.targeted_vs_full_parity === true
                      ? 'PASS'
                      : receipt.comparison.targeted_vs_full_parity === false
                        ? 'MISMATCH'
                        : 'Not run'
                  }
                  subtext={receipt.source_changed ? 'Source changed' : 'No source change'}
                />
              </div>

              <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Separated Stage Latencies (Wall Clock)</h3>
                  <span className="text-xs text-slate-600 dark:text-slate-300" title={receiptTime.utc}>
                    Recorded {receiptTime.local}
                  </span>
                </div>
                <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-xs sm:grid-cols-4">
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Source analysis</dt>
                    <dd className="tabular-nums font-mono text-slate-800 dark:text-slate-200">{fmtMs(receipt.comparison.timings_ms.source_extract_ms)}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Canonicalization</dt>
                    <dd className="tabular-nums font-mono text-slate-800 dark:text-slate-200">{fmtMs(receipt.comparison.timings_ms.canonicalize_ms)}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Impact selection</dt>
                    <dd className="tabular-nums font-mono text-slate-800 dark:text-slate-200">{fmtMs(receipt.comparison.timings_ms.impact_select_ms)}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Rule revalidation</dt>
                    <dd className="tabular-nums font-mono text-slate-800 dark:text-slate-200">{fmtMs(receipt.comparison.timings_ms.reval_ms)}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Persistence commit</dt>
                    <dd className="tabular-nums font-mono text-slate-800 dark:text-slate-200">{fmtMs(receipt.comparison.timings_ms.persistence_ms)}</dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Derived stage total</dt>
                    <dd className="tabular-nums font-mono font-semibold text-slate-900 dark:text-slate-100">{fmtMs(receipt.comparison.timings_ms.end_to_end_ms)}</dd>
                  </div>
                </dl>
                <details className="pt-1 text-xs text-slate-600 dark:text-slate-300">
                  <summary className="cursor-pointer select-none hover:underline">Receipt technical details</summary>
                  <p className="mt-1 font-mono text-[11px] break-all">
                    op={receipt.operation_id} · snapshot=#{receipt.snapshot.snapshot_sequence} (prev #{receipt.previous_snapshot.snapshot_sequence ?? 'none'}) · recorded_utc={receiptTime.utc} · state_sha={receipt.derived_state_sha256.slice(0, 16)}…
                  </p>
                </details>
              </div>
            </div>
          )}
        </section>
      ) : !legacyMetrics ? (
        <div className="rounded-lg border border-slate-200 bg-slate-50 px-6 py-10 text-center space-y-3 dark:border-slate-800 dark:bg-slate-900/50">
          <div className="flex justify-center text-slate-400">
            <FlaskConical size={40} strokeWidth={1.5} aria-hidden />
          </div>
          <p className="text-base font-medium text-slate-800 dark:text-slate-100">No Comparator Run Recorded Yet</p>
          <p className="mx-auto max-w-xl text-sm text-slate-600 dark:text-slate-300">
            {unavailableMsg ?? 'Durable research receipts are unavailable until the project is indexed and compared.'} Run a refresh on{' '}
            <Link href="/changes" className="font-medium underline text-blue-700 dark:text-blue-300">Changes</Link>{' '}
            to generate verified comparator telemetry. No simulated metrics are shown.
          </p>
          {status && status.status !== 'UNINITIALIZED' && (
            <button
              type="button"
              disabled={runningComp}
              onClick={() => { void handleRunComparatorPass(); }}
              className="rounded-md bg-blue-700 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
            >
              {runningComp ? 'Running…' : 'Refresh & Run Comparator'}
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="font-semibold text-slate-900 dark:text-slate-100">Session Comparator Parity:</span>
              <StatusBadge status={legacyMetrics.targeted_vs_full_parity ? 'CURRENT' : 'INVALIDATED'} />
              <span className="text-xs text-slate-600 dark:text-slate-300">
                In-process session telemetry (legacy route)
              </span>
            </div>
            <button
              type="button"
              disabled={runningComp}
              onClick={() => { void handleRunComparatorPass(); }}
              className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
            >
              {runningComp ? 'Running…' : 'Re-run Comparator'}
            </button>
          </div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <MetricCard
              label="Targeted vs. Full Evals"
              value={`${legacyMetrics.evals_existing_targeted} / ${legacyMetrics.evals_existing_full}`}
              subtext={`Eligible: ${legacyMetrics.eligible_existing_count}, Selected: ${legacyMetrics.selected_existing_count}`}
            />
            <MetricCard
              label="Avoided Rule Work"
              value={legacyMetrics.avoided_existing_pct != null ? `${legacyMetrics.avoided_existing_pct.toFixed(1)}%` : 'N/A'}
              subtext={`${legacyMetrics.avoided_count} avoided · ${legacyMetrics.newly_derived_count} newly added`}
            />
            <MetricCard
              label="Stale Rate / UBI"
              value={`${(legacyMetrics.stale_belief_rate * 100).toFixed(1)}% / ${(legacyMetrics.unaffected_belief_invariance * 100).toFixed(1)}%`}
              subtext="Unaffected belief invariance"
            />
            <MetricCard
              label="Derived Stage Time"
              value={fmtMs(legacyMetrics.timings_ms.end_to_end_ms)}
              subtext={`Extract: ${fmtMs(legacyMetrics.timings_ms.source_extract_ms)}`}
            />
          </div>
        </div>
      )}

      {derived.length > 0 && (
        <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Tracked Derived Beliefs ({derived.length})</h2>
            <Link href="/revalidate" prefetch={false} className="text-xs font-medium text-blue-700 hover:underline dark:text-blue-300">
              Create or inspect derived rules →
            </Link>
          </div>
          <div
            tabIndex={0}
            aria-label="Tracked derived beliefs table"
            className="overflow-x-auto rounded border border-slate-100 dark:border-slate-800"
          >
            <table className="w-full min-w-[820px] table-fixed divide-y divide-slate-200 text-xs dark:divide-slate-800">
              <thead className="bg-slate-50 dark:bg-slate-800/70">
                <tr>
                  <th className="w-[34%] whitespace-nowrap px-3 py-2 text-left font-medium text-slate-700 dark:text-slate-200">Belief ID</th>
                  <th className="w-[24%] whitespace-nowrap px-3 py-2 text-left font-medium text-slate-700 dark:text-slate-200">Rule</th>
                  <th className="w-[18%] whitespace-nowrap px-3 py-2 text-left font-medium text-slate-700 dark:text-slate-200">Research State</th>
                  <th className="w-[16%] whitespace-nowrap px-3 py-2 text-left font-medium text-slate-700 dark:text-slate-200">Storage Status</th>
                  <th className="w-[8%] whitespace-nowrap px-3 py-2 text-left font-medium text-slate-700 dark:text-slate-200">Version</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {derived.map((b) => (
                  <tr key={b.belief_id}>
                    <td className="break-words px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300">
                      <Link href={`/knowledge?select=${encodeURIComponent(b.belief_id)}`} className="text-[var(--color-accent-text)] hover:underline">
                        {b.belief_id}
                      </Link>
                      {b.pending_revalidation && (
                        <span className="ml-2 inline-block rounded bg-amber-100 px-1.5 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                          PENDING
                        </span>
                      )}
                    </td>
                    <td className="break-all px-3 py-1.5 font-mono text-slate-600 dark:text-slate-300">{b.rule_id}</td>
                    <td className="px-3 py-1.5">
                      <DerivedStatusCell kind="research" storedStatus={b.research_state} pending={b.pending_revalidation} />
                    </td>
                    <td className="px-3 py-1.5">
                      <DerivedStatusCell kind="storage" storedStatus={b.storage_status} pending={b.pending_revalidation} />
                    </td>
                    <td className="px-3 py-1.5 tabular-nums text-slate-600 dark:text-slate-300">v{b.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

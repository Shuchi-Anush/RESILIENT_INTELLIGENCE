import Link from 'next/link';
import type { DerivedReconcileResponseDto, ReconcileResponseDto } from '@/lib/api/types';
import { decodeReadableText, formatTimestampLocal } from '@/lib/utils/identifiers';

interface Props {
  result: ReconcileResponseDto | null;
  derivedOnlyResult?: DerivedReconcileResponseDto | null;
}

export default function ImpactVsAvoidedReport({ result, derivedOnlyResult }: Props) {
  if (!result && !derivedOnlyResult) return null;

  const derivedReport = result?.derived ?? derivedOnlyResult ?? null;
  const avoidedPct = result ? (result.avoided_ratio * 100).toFixed(1) : null;
  const isNoOp = Boolean(
    result && result.revalidated_count === 0 && result.invalidated_count === 0 && result.added_count === 0,
  );
  const commitTime = formatTimestampLocal(result?.system_time);

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Reconciliation Result
          </h2>
          {isNoOp && (
            <span className="rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
              No-op negative control
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-3 text-xs font-medium">
          <Link href="/knowledge" className="text-blue-700 hover:underline dark:text-blue-300">
            Inspect Knowledge →
          </Link>
          <Link href="/research" className="text-blue-700 hover:underline dark:text-blue-300">
            Research Lab →
          </Link>
        </div>
      </div>

      {isNoOp && (
        <div role="status" className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300">
          <strong>Negative control result:</strong> Zero beliefs changed and all {result?.unaffected_belief_ids.length} existing beliefs were preserved untouched. Source analysis still ran (see stage timings below), so this verifies zero false updates rather than end-to-end speedup.
        </div>
      )}

      {result?.human_narrative && !isNoOp && (
        <p className="text-sm text-slate-700 dark:text-slate-200 leading-relaxed">
          {result.human_narrative.replace('changes in global', 'global reconciliation')}
        </p>
      )}

      {result && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-center dark:border-blue-900 dark:bg-blue-950/40">
              <p className="tabular-nums text-2xl font-bold text-blue-800 dark:text-blue-200">{result.revalidated_count}</p>
              <p className="text-xs font-medium text-blue-800 dark:text-blue-200 mt-0.5">Revalidated</p>
            </div>
            <div
              className={
                result.invalidated_count > 0
                  ? 'rounded-lg border border-red-200 bg-red-50 p-3 text-center dark:border-red-900 dark:bg-red-950/40'
                  : 'rounded-lg border border-slate-200 bg-slate-50 p-3 text-center dark:border-slate-800 dark:bg-slate-800/60'
              }
            >
              <p
                className={
                  result.invalidated_count > 0
                    ? 'tabular-nums text-2xl font-bold text-red-800 dark:text-red-200'
                    : 'tabular-nums text-2xl font-bold text-slate-900 dark:text-slate-100'
                }
              >
                {result.invalidated_count}
              </p>
              <p
                className={
                  result.invalidated_count > 0
                    ? 'text-xs font-medium text-red-800 dark:text-red-200 mt-0.5'
                    : 'text-xs font-medium text-slate-700 dark:text-slate-300 mt-0.5'
                }
              >
                Invalidated
              </p>
            </div>
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-center dark:border-emerald-900 dark:bg-emerald-950/40">
              <p className="tabular-nums text-2xl font-bold text-emerald-800 dark:text-emerald-200">{result.added_count}</p>
              <p className="text-xs font-medium text-emerald-800 dark:text-emerald-200 mt-0.5">Added</p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-center dark:border-slate-800 dark:bg-slate-800/60">
              <p className="tabular-nums text-2xl font-bold text-slate-900 dark:text-slate-100">{result.avoided_count}</p>
              <p className="text-xs font-medium text-slate-700 dark:text-slate-300 mt-0.5">
                {isNoOp ? `Unaffected preserved (${avoidedPct}%)` : `Untouched (${avoidedPct}%)`}
              </p>
            </div>
          </div>

          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
            <dt className="text-slate-500 dark:text-slate-400">Provenance-only updates</dt>
            <dd className="tabular-nums text-slate-700 dark:text-slate-200">{result.provenance_updated_count}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Unaffected beliefs preserved</dt>
            <dd className="tabular-nums text-slate-700 dark:text-slate-200">{result.unaffected_belief_ids.length} / {result.total_beliefs} (base + derived rows)</dd>
            {result.system_time && (
              <>
                <dt className="text-slate-500 dark:text-slate-400">Commit time</dt>
                <dd className="text-slate-700 dark:text-slate-300" title={commitTime.utc}>
                  {commitTime.local} <span className="font-mono text-[10px] text-slate-500">({commitTime.utc})</span>
                </dd>
              </>
            )}
          </dl>

          {result.pipeline_timings_ms && (
            <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs dark:border-slate-800 dark:bg-slate-800/50">
              <span className="font-semibold text-slate-700 dark:text-slate-200">Pipeline stage timings (ms): </span>
              <span className="tabular-nums font-mono text-slate-700 dark:text-slate-200">
                source_analysis={result.pipeline_timings_ms.graphify_extract_ms != null ? result.pipeline_timings_ms.graphify_extract_ms.toFixed(1) : '—'} ·{' '}
                normalize={result.pipeline_timings_ms.adapter_normalize_ms != null ? result.pipeline_timings_ms.adapter_normalize_ms.toFixed(1) : '—'} ·{' '}
                base_reval={result.pipeline_timings_ms.belief_revalidation_ms != null ? result.pipeline_timings_ms.belief_revalidation_ms.toFixed(1) : '—'}
              </span>
            </div>
          )}

          {result.explanations && result.explanations.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                Why Knowledge Changed ({result.explanations.length} Transition Records)
              </h3>
              <div className="max-h-60 overflow-y-auto rounded border border-slate-200 dark:border-slate-800">
                <table className="min-w-full divide-y divide-slate-200 text-xs dark:divide-slate-800">
                  <thead className="bg-slate-50 dark:bg-slate-800/70">
                    <tr>
                      <th className="px-3 py-1.5 text-left font-medium text-slate-600 dark:text-slate-300">Disposition</th>
                      <th className="px-3 py-1.5 text-left font-medium text-slate-600 dark:text-slate-300">Belief ID</th>
                      <th className="px-3 py-1.5 text-left font-medium text-slate-600 dark:text-slate-300">Reason / Evidence</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {result.explanations.map((ex, i) => (
                      <tr key={`${ex.belief_id}-${i}`}>
                        <td className="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300">{ex.disposition}</td>
                        <td className="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300 break-all max-w-[220px]">
                          <Link
                            href={`/knowledge?select=${encodeURIComponent(ex.belief_id)}`}
                            className="text-blue-700 hover:underline dark:text-blue-400"
                          >
                            {decodeReadableText(ex.belief_id)}
                          </Link>
                        </td>
                        <td className="px-3 py-1.5 text-slate-600 dark:text-slate-300">
                          <div>{decodeReadableText(ex.reason)}</div>
                          {ex.evidence_id && (
                            <div className="font-mono text-[11px] text-slate-400 break-all">{decodeReadableText(ex.evidence_id)}</div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {derivedReport && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-2 text-xs dark:border-slate-800 dark:bg-slate-800/50">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-slate-700 dark:text-slate-200">Derived Revalidation &amp; Full Comparator Summary</span>
            <span
              className={`rounded px-2 py-0.5 font-medium ${
                derivedReport.metrics.targeted_vs_full_parity
                  ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                  : 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300'
              }`}
            >
              {derivedReport.metrics.targeted_vs_full_parity ? 'Parity PASS' : 'Parity MISMATCH'}
            </span>
          </div>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-4">
            <div>
              <dt className="text-slate-500 dark:text-slate-400">Derived affected</dt>
              <dd className="font-semibold text-slate-800 dark:text-slate-100">{derivedReport.derived.affected_count} / {derivedReport.derived.total_derived}</dd>
            </div>
            <div>
              <dt className="text-slate-500 dark:text-slate-400">Newly derived (N_new)</dt>
              <dd className="font-semibold text-slate-800 dark:text-slate-100">{derivedReport.derived.newly_created_count}</dd>
            </div>
            <div>
              <dt className="text-slate-500 dark:text-slate-400">Targeted vs Full evals</dt>
              <dd className="font-semibold text-slate-800 dark:text-slate-100">
                {derivedReport.metrics.evals_existing_targeted} vs {derivedReport.metrics.evals_existing_full}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500 dark:text-slate-400">Avoided existing</dt>
              <dd className="font-semibold text-slate-800 dark:text-slate-100">
                {derivedReport.metrics.avoided_existing_pct != null
                  ? `${derivedReport.metrics.avoided_existing_pct.toFixed(1)}%`
                  : 'N/A'}
              </dd>
            </div>
          </dl>
          {derivedReport.derived.affected_ids.length > 0 && (
            <p className="font-mono text-[11px] text-slate-600 dark:text-slate-300 break-all">
              Affected derived: {derivedReport.derived.affected_ids.join(', ')}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

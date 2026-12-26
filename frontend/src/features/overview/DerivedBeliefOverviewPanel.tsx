'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { fetchDerivedBeliefs, ApiError } from '@/lib/api/client';
import type { DerivedBeliefViewDto } from '@/lib/api/types';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import EmptyState from '@/components/ui/EmptyState';
import DerivedStatusCell from '@/components/ui/DerivedStatusCell';
import { describeDerivedRule, shortSymbol } from '@/lib/utils/identifiers';

export default function DerivedBeliefOverviewPanel() {
  const [rows, setRows] = useState<DerivedBeliefViewDto[] | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    fetchDerivedBeliefs()
      .then((d) => { if (active) setRows(d); })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  if (loading) return <LoadingSpinner />;
  if (error) return <ErrorBanner error={error} />;
  if (!rows?.length) {
    return (
      <EmptyState
        heading="No derived beliefs evaluated yet"
        body="Bootstrap or register a derived rule (DIRECT_EXACT, R1–R6) on Revalidate to track multi-evidence and transitive beliefs."
      />
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
        <thead className="bg-slate-50 dark:bg-slate-800/70">
          <tr>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Derived Belief</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Rule</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Research State</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Storage Status</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Support</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Explanation</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {rows.map((d) => (
            <tr key={d.belief_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
              <td className="px-4 py-2 max-w-[240px]">
                <Link
                  href={`/dependencies?select=${encodeURIComponent(d.belief_id)}`}
                  title={d.belief_id}
                  className="font-medium text-blue-700 hover:underline dark:text-blue-400"
                >
                  {shortSymbol(d.belief_id)}
                </Link>
                <div className="font-mono text-[11px] text-slate-500 truncate" title={d.belief_id}>
                  {d.belief_id}
                </div>
                {d.pending_revalidation && (
                  <span className="mt-1 inline-block rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                    PENDING
                  </span>
                )}
                {d.conflict_flag && (
                  <span className="ml-1 mt-1 inline-block rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-medium text-red-800 dark:bg-red-950 dark:text-red-300">
                    CONFLICT
                  </span>
                )}
              </td>
              <td className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300">
                <div className="font-mono">{d.rule_id}</div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">{describeDerivedRule(d.rule_id).title}</div>
              </td>
              <td className="px-4 py-2">
                <DerivedStatusCell
                  kind="research"
                  storedStatus={d.research_state}
                  pending={d.pending_revalidation}
                />
              </td>
              <td className="px-4 py-2">
                <DerivedStatusCell
                  kind="storage"
                  storedStatus={d.storage_status}
                  pending={d.pending_revalidation}
                />
              </td>
              <td className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300">
                {d.active_supports.length} active ({d.evidence_ids.length} fixed ref{d.evidence_ids.length === 1 ? '' : 's'}) · v{d.version}
              </td>
              <td className="px-4 py-2 text-xs text-slate-600 dark:text-slate-300 max-w-md">{d.explanation}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

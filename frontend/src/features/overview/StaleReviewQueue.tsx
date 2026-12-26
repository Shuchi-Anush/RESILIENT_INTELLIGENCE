'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { fetchBeliefs, ApiError } from '@/lib/api/client';
import type { BeliefModelDto } from '@/lib/api/types';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import EmptyState from '@/components/ui/EmptyState';
import { formatTemporalField, shortSymbol } from '@/lib/utils/identifiers';

export default function StaleReviewQueue() {
  const [beliefs, setBeliefs] = useState<BeliefModelDto[] | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchBeliefs('STALE')
      .then((b) => { setBeliefs(b); })
      .catch((e: unknown) => { setError(e instanceof Error ? e : new Error(String(e))); })
      .finally(() => { setLoading(false); });
  }, []);

  if (loading) return <LoadingSpinner />;
  if (error) return <ErrorBanner error={error} />;
  if (!beliefs?.length) {
    return (
      <EmptyState heading="No STALE beliefs — active knowledge is settled" />
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
      <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
        <thead className="bg-slate-50 dark:bg-slate-800/70">
          <tr>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Belief</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Description</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Confidence Tag</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Valid From</th>
            <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">System From</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800 dark:bg-slate-900">
          {beliefs.map((b) => (
            <tr key={b.belief_id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
              <td className="px-4 py-2 max-w-xs">
                <Link
                  href={`/dependencies?select=${encodeURIComponent(b.belief_id)}`}
                  className="font-medium text-blue-700 hover:underline dark:text-blue-400"
                >
                  {shortSymbol(b.belief_id)}
                </Link>
                <div className="font-mono text-[11px] text-slate-500 break-all">{b.belief_id}</div>
                {b.pending_revalidation && (
                  <span className="mt-1 inline-block rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                    PENDING REVAL
                  </span>
                )}
              </td>
              <td className="px-4 py-2 text-slate-700 dark:text-slate-200 max-w-sm">{b.description}</td>
              <td className="px-4 py-2 text-slate-600 dark:text-slate-300">{(b.confidence * 100).toFixed(1)}%</td>
              <td className="px-4 py-2 text-slate-500 font-mono text-xs">{formatTemporalField(b.valid_from, 'start')}</td>
              <td className="px-4 py-2 text-slate-500 font-mono text-xs">{b.system_from}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

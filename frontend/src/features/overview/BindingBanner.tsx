'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { fetchStatus } from '@/lib/api/client';
import type { StatusResponseDto } from '@/lib/api/types';
import LoadingSpinner from '@/components/ui/LoadingSpinner';

export default function BindingBanner() {
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    fetchStatus()
      .then((s) => { if (active) setStatus(s); })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  if (loading) return <LoadingSpinner />;
  if (error || !status) return null;

  return (
    <div className="space-y-2">
      {status.status === 'UNINITIALIZED' && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
          No codebase bound yet — run Bootstrap below or on the{' '}
          <Link href="/revalidate" className="font-medium underline">Revalidate page</Link>{' '}
          using a corpus path confined to the backend workspace.
        </div>
      )}

      {status.degraded && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200">
          <span className="font-semibold">System degraded: </span>
          {status.degraded_reason || 'Unknown reason'}
        </div>
      )}

      {!status.degraded && status.status !== 'UNINITIALIZED' && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="font-semibold">Repository connected</span>
              {status.extractor_version && (
                <span className="text-xs opacity-85">Source Analysis</span>
              )}
            </div>
            <details className="text-xs opacity-90">
              <summary className="cursor-pointer select-none hover:underline">Technical connection details</summary>
              <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[11px]">
                {status.corpus_id && <span>id: {status.corpus_id}</span>}
                {status.contract_version && <span>contract: {status.contract_version}</span>}
                {status.corpus_root && <span className="break-all">{status.corpus_root}</span>}
              </div>
            </details>
          </div>
          <Link
            href="/explore"
            prefetch={false}
            className="rounded border border-emerald-300 bg-white px-2.5 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-100 dark:border-emerald-800 dark:bg-slate-900 dark:text-emerald-300 dark:hover:bg-slate-800"
          >
            Open Code Graph →
          </Link>
        </div>
      )}

      {status.derived_pending && (
        <div role="status" className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-2.5 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
          <span className="font-semibold">Derived revalidation pending: </span>
          Committed evidence awaits derived rule re-evaluation; prior stored states are flagged until evaluation completes.
        </div>
      )}

      {status.derived_error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-2.5 text-sm text-red-900 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200">
          <span className="font-semibold">Derived engine error: </span>
          {status.derived_error}
        </div>
      )}
    </div>
  );
}

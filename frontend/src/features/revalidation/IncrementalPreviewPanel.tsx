'use client';

import { useState } from 'react';
import { ApiError, postIncrementalPreview } from '@/lib/api/client';
import type { IncrementalPreviewDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import StatusBadge from '@/components/ui/StatusBadge';

interface Props {
  disabled?: boolean;
}

export default function IncrementalPreviewPanel({ disabled = false }: Props) {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [preview, setPreview] = useState<IncrementalPreviewDto | null>(null);

  async function handleRunPreview() {
    if (running || disabled) return;
    setRunning(true);
    setError(null);
    try {
      const res = await postIncrementalPreview();
      setPreview(res);
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Preview Knowledge Changes
            </h2>
            <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
              Read-only check
            </span>
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Compares incremental Source Analysis against a full pass without committing or modifying your snapshot or beliefs.
          </p>
        </div>

        <button
          type="button"
          disabled={running || disabled}
          onClick={() => { void handleRunPreview(); }}
          className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
        >
          {running ? 'Running Preview…' : 'Preview Knowledge Changes'}
        </button>
      </div>

      {error && <ErrorBanner error={error} />}

      {preview && (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-950/60">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <StatusBadge status={preview.phase} />
              <span className="font-semibold text-slate-800 dark:text-slate-100">
                {preview.equivalent
                  ? 'Native incremental matched forced oracle (diagnostic only)'
                  : 'Mismatch detected vs. forced oracle'}
              </span>
            </div>
            <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
              artifact {preview.artifact_id}
            </span>
          </div>

          {!preview.equivalent && (
            <div role="alert" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-200">
              <strong>Authority preserved:</strong> Native incremental update missed or differed from forced extraction (e.g., cross-file <span className="font-mono">uses</span> relationship changes). Preview did NOT commit any evidence or promote changes. Run Authoritative Reconciliation (<span className="font-mono">--force</span>) below.
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900">
              <div className="text-slate-500 dark:text-slate-400">Incremental-Only</div>
              <div className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-100">{preview.differences.incremental_only}</div>
            </div>
            <div className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900">
              <div className="text-slate-500 dark:text-slate-400">Forced-Only</div>
              <div className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-100">{preview.differences.forced_only}</div>
            </div>
            <div className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900">
              <div className="text-slate-500 dark:text-slate-400">Semantic Diffs</div>
              <div className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-100">{preview.differences.semantic}</div>
            </div>
            <div className="rounded border border-slate-200 bg-white p-2.5 dark:border-slate-800 dark:bg-slate-900">
              <div className="text-slate-500 dark:text-slate-400">Provenance Diffs</div>
              <div className="mt-0.5 text-lg font-semibold text-slate-900 dark:text-slate-100">{preview.differences.provenance}</div>
            </div>
          </div>

          <dl className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">Base Snapshot (s{preview.base_snapshot_sequence}): </dt>
              <dd className="inline font-mono text-slate-700 dark:text-slate-300">{preview.base_snapshot_hash.slice(0, 14)}…</dd>
            </div>
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">Working Source Hash: </dt>
              <dd className="inline font-mono text-slate-700 dark:text-slate-300">
                {preview.candidate_snapshot_hash.slice(0, 14)}…
                {preview.candidate_snapshot_hash !== preview.base_snapshot_hash ? ' (modified vs committed)' : ' (unchanged)'}
              </dd>
            </div>
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">Staged Timing (native vs forced): </dt>
              <dd className="inline font-mono text-slate-700 dark:text-slate-300">
                {preview.native_seconds.toFixed(3)}s vs {preview.forced_seconds.toFixed(3)}s
              </dd>
            </div>
            <div>
              <dt className="inline text-slate-500 dark:text-slate-400">AST Cache Hits: </dt>
              <dd className="inline font-mono text-slate-700 dark:text-slate-300">
                native={preview.native_ast_cache_hits ?? 'null'} · forced={preview.forced_ast_cache_hits ?? 'null'}
              </dd>
            </div>
          </dl>
        </div>
      )}
    </div>
  );
}

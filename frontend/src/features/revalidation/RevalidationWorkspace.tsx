'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { fetchStatus, runProjectOperationAndWait } from '@/lib/api/client';
import type { StatusResponseDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import BindingBanner from '@/features/overview/BindingBanner';
import BootstrapPanel from '@/features/revalidation/BootstrapPanel';
import IncrementalPreviewPanel from '@/features/revalidation/IncrementalPreviewPanel';
import RegisterDerivedRulePanel from '@/features/revalidation/RegisterDerivedRulePanel';
import TargetedReconcileForm from '@/features/revalidation/TargetedReconcileForm';

export default function RevalidationWorkspace({ projectId }: { projectId?: string }) {
  const managed = Boolean(projectId);
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshingProject, setRefreshingProject] = useState(false);
  const [projectError, setProjectError] = useState<Error | null>(null);

  async function handleManagedRefresh() {
    if (!projectId || refreshingProject) return;
    setRefreshingProject(true);
    setProjectError(null);
    try {
      await runProjectOperationAndWait(projectId, 'refresh');
      setRefreshKey((n) => n + 1);
    } catch (e) {
      setProjectError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setRefreshingProject(false);
    }
  }

  useEffect(() => {
    let active = true;
    fetchStatus({ bypassCache: true })
      .then((s) => { if (active) setStatus(s); })
      .catch(() => { /* forms handle unreachable errors */ });
    return () => { active = false; };
  }, [refreshKey]);

  const isBound = Boolean(status && status.status !== 'UNINITIALIZED');

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[1.85rem] font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Rules &amp; Preview
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Register deterministic derived belief rules, preview non-mutating source updates against forced extraction, or reconcile snapshots.
        </p>
      </div>

      <BindingBanner key={`bb-${refreshKey}`} />

      {managed ? (
        <div className="rounded-lg border border-slate-200 bg-white p-4 text-sm space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-slate-700 dark:text-slate-200">
              Manage source updates in the project workspace or trigger authoritative reconciliation directly on the active project.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={refreshingProject}
                onClick={() => { void handleManagedRefresh(); }}
                className="rounded-md bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
              >
                {refreshingProject ? 'Refreshing & Reconciling…' : 'Refresh Project & Reconcile'}
              </button>
              <Link href="/changes" prefetch={false} className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                Open Changes &amp; Reviews →
              </Link>
            </div>
          </div>
          {projectError && <ErrorBanner error={projectError} onRetry={() => { void handleManagedRefresh(); }} />}
        </div>
      ) : !isBound ? (
        <details open className="rounded-lg border border-slate-200 dark:border-slate-800">
          <summary className="cursor-pointer select-none rounded-lg bg-slate-50 px-4 py-3 text-sm font-medium text-slate-700 hover:bg-slate-100 dark:bg-slate-900 dark:text-slate-200">
            Bootstrap — Initialize Bound Corpus
          </summary>
          <div className="p-4">
            <BootstrapPanel onSuccess={() => setRefreshKey((n) => n + 1)} />
          </div>
        </details>
      ) : (
        <details className="rounded-lg border border-slate-200 dark:border-slate-800">
          <summary className="cursor-pointer select-none rounded-lg bg-slate-50 px-4 py-3 text-sm font-medium text-slate-700 hover:bg-slate-100 dark:bg-slate-900 dark:text-slate-200">
            Bootstrap Status (corpus already bound: {status?.corpus_id})
          </summary>
          <div className="p-4">
            <BootstrapPanel onSuccess={() => setRefreshKey((n) => n + 1)} />
          </div>
        </details>
      )}

      <IncrementalPreviewPanel disabled={!isBound} />

      {!managed && <TargetedReconcileForm onReconciled={() => setRefreshKey((n) => n + 1)} />}

      <details id="derived-rules" open className="rounded-lg border border-slate-200 dark:border-slate-800">
        <summary className="cursor-pointer select-none rounded-lg bg-slate-50 px-4 py-3 text-sm font-medium text-slate-800 hover:bg-slate-100 dark:bg-slate-900 dark:text-slate-200">
          Create Derived Belief Rule (DIRECT_EXACT, R1–R6)
        </summary>
        <div className="border-t border-slate-200 dark:border-slate-800">
          <RegisterDerivedRulePanel onRegistered={() => setRefreshKey((n) => n + 1)} />
        </div>
      </details>
    </div>
  );
}

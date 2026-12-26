'use client';

import { useEffect, useState } from 'react';
import DualTimelineQueryBar from '@/features/history/DualTimelineQueryBar';
import SnapshotDiffTable from '@/features/history/SnapshotDiffTable';
import { fetchStatus } from '@/lib/api/client';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { formatTimestampLocal } from '@/lib/utils/identifiers';
import type { BeliefModelDto, StatusResponseDto } from '@/lib/api/types';

export default function TimelinePage() {
  const [beliefs, setBeliefs] = useState<BeliefModelDto[] | null>(null);
  const [queryMeta, setQueryMeta] = useState<{ mode: string; at: string } | null>(null);
  const [status, setStatus] = useState<StatusResponseDto | null>(null);

  useEffect(() => {
    let active = true;
    fetchStatus({ bypassCache: true })
      .then((s) => {
        if (active) setStatus(s);
      })
      .catch(() => {
        // History queries surface reachability errors on submit
      });
    return () => { active = false; };
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[1.75rem] sm:text-[1.875rem] font-semibold leading-[1.15] text-slate-900 dark:text-slate-100">
          Timeline
        </h1>
        <p className="mt-1.5 max-w-[65ch] text-[15px] text-slate-600 dark:text-slate-300">
          Rewind what RI recorded over time and distinguish recording time from real-world validity intervals.
        </p>
      </div>

      {status?.derived_pending && (
        <div role="status" className="ri-surface-subtle bg-amber-50/90 px-4 py-2.5 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          <span className="font-semibold">Pending revalidation: </span>
          Historical rows reflect revisions committed before pending derived evaluation.
        </div>
      )}
      {status?.derived_error && (
        <div role="alert" className="ri-surface-subtle bg-red-50/90 px-4 py-2.5 text-sm text-red-900 dark:bg-red-950/40 dark:text-red-200">
          <span className="font-semibold">Derived engine issue: </span>
          {status.derived_error}
        </div>
      )}

      <DualTimelineQueryBar
        lastSystemTime={status?.last_system_time}
        onModeChange={() => {
          setBeliefs(null);
          setQueryMeta(null);
        }}
        onResults={(rows, mode, at, userInitiated) => {
          setBeliefs(rows);
          setQueryMeta({ mode, at });
          if (userInitiated) markModuleComplete('history-timeline', 'action');
        }}
      />

      {queryMeta && (
        <div className="text-xs text-slate-600 dark:text-slate-300">
          {queryMeta.mode === 'system' ? 'System-time snapshot' : 'Valid-time interval'} as of{' '}
          <strong className="tabular-nums text-slate-900 dark:text-slate-100">{formatTimestampLocal(queryMeta.at).local}</strong>{' '}
          <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
            ({formatTimestampLocal(queryMeta.at).utc})
          </span>{' '}
          · <span className="tabular-nums">{beliefs?.length ?? 0}</span> {(beliefs?.length ?? 0) === 1 ? 'record' : 'records'}
        </div>
      )}

      <SnapshotDiffTable beliefs={beliefs} />
    </div>
  );
}

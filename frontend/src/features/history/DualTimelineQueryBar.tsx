'use client';

import { useEffect, useRef, useState } from 'react';
import { fetchHistorySystem, fetchHistoryValid, ApiError } from '@/lib/api/client';
import type { BeliefModelDto } from '@/lib/api/types';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import { formatTimestampLocal } from '@/lib/utils/identifiers';

type TabId = 'system' | 'valid';

interface Props {
  lastSystemTime?: string | null;
  onResults: (beliefs: BeliefModelDto[], mode: TabId, queriedAt: string, userInitiated?: boolean) => void;
  onModeChange?: (mode: TabId) => void;
}

function toDatetimeLocalValue(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export default function DualTimelineQueryBar({ lastSystemTime, onResults, onModeChange }: Props) {
  const [tab, setTab] = useState<TabId>('system');
  const [asOf, setAsOf] = useState('');
  const [systemTime, setSystemTime] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const autoLoadedRef = useRef(false);

  async function runWithIso(isoAsOf: string, isoSystem?: string, mode: TabId = tab, userInitiated = false) {
    setLoading(true);
    setError(null);
    try {
      const results =
        mode === 'system'
          ? await fetchHistorySystem(isoAsOf)
          : await fetchHistoryValid(isoAsOf, isoSystem);
      onResults(results, mode, isoAsOf, userInitiated);
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setLoading(false);
    }
  }

  // Automatically load the latest committed snapshot on first visit so Timeline is never blank.
  useEffect(() => {
    if (!lastSystemTime || autoLoadedRef.current) return;
    autoLoadedRef.current = true;
    const t = window.setTimeout(() => {
      setAsOf(toDatetimeLocalValue(lastSystemTime));
      void runWithIso(lastSystemTime, undefined, 'system');
    }, 0);
    return () => window.clearTimeout(t);
  }, [lastSystemTime]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!asOf) return;
    const isoAsOf = new Date(asOf).toISOString();
    const isoSystem = systemTime ? new Date(systemTime).toISOString() : undefined;
    await runWithIso(isoAsOf, isoSystem, tab, true);
  }

  function applyQuickPreset(iso: string) {
    setAsOf(toDatetimeLocalValue(iso));
    void runWithIso(iso, systemTime ? new Date(systemTime).toISOString() : undefined, tab, true);
  }

  const latestFmt = formatTimestampLocal(lastSystemTime);

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-4 dark:border-slate-800 dark:bg-slate-900">
      {/* Compact Bitemporal Explainer */}
      <div className="grid gap-3 rounded-md border border-slate-200 bg-slate-50/70 p-3 text-xs sm:grid-cols-2 dark:border-slate-800 dark:bg-slate-950/60">
        <div>
          <strong className="text-slate-900 dark:text-slate-100">System time (recording clock)</strong>
          <p className="mt-0.5 text-slate-600 dark:text-slate-300">
            When RI recorded each belief revision in the ledger. Use this to rewind snapshots and inspect before/after transitions.
          </p>
        </div>
        <div>
          <strong className="text-slate-900 dark:text-slate-100">Valid time (real-world interval)</strong>
          <p className="mt-0.5 text-slate-600 dark:text-slate-300">
            When a claim applies in the real world. Entries with an unknown start date are omitted rather than invented.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 dark:border-slate-800">
        <div className="flex flex-wrap gap-2">
          {(['system', 'valid'] as TabId[]).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => {
                setTab(t);
                setError(null);
                onModeChange?.(t);
                const iso = asOf ? new Date(asOf).toISOString() : lastSystemTime;
                if (iso) void runWithIso(iso, systemTime ? new Date(systemTime).toISOString() : undefined, t);
              }}
              className={[
                'px-4 py-2 text-sm font-medium transition-colors',
                tab === t
                  ? 'border-b-2 border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300'
                  : 'text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200',
              ].join(' ')}
            >
              {t === 'system' ? 'System-Time Snapshot' : 'Valid-Time Interval'}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap gap-1.5 pb-1 text-xs">
          {lastSystemTime && (
            <button
              type="button"
              onClick={() => applyQuickPreset(lastSystemTime)}
              title={latestFmt.utc ? `Canonical UTC: ${latestFmt.utc}` : undefined}
              className="rounded border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-800 hover:bg-blue-100 dark:border-blue-900 dark:bg-blue-950/50 dark:text-blue-200"
            >
              Latest Snapshot
            </button>
          )}
          <button
            type="button"
            onClick={() => applyQuickPreset(new Date().toISOString())}
            className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            Now (Local)
          </button>
          <button
            type="button"
            onClick={() => applyQuickPreset(new Date(Date.now() - 3600_000).toISOString())}
            className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            −1 Hour
          </button>
        </div>
      </div>

      <form onSubmit={(e) => { void handleSubmit(e); }} className="flex flex-wrap items-end gap-3">
        <div>
          <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1" htmlFor="ht-asof">
            {tab === 'system' ? 'As of (local time)' : 'Valid at (local time)'}
          </label>
          <input
            id="ht-asof"
            name="as_of"
            type="datetime-local"
            step="1"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
            required
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </div>
        {tab === 'valid' && (
          <div>
            <label className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1" htmlFor="ht-sys">
              System time context <span className="font-normal text-slate-500 dark:text-slate-400">(optional · local)</span>
            </label>
            <input
              id="ht-sys"
              name="system_time"
              type="datetime-local"
              step="1"
              value={systemTime}
              onChange={(e) => setSystemTime(e.target.value)}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </div>
        )}
        <button
          type="submit"
          disabled={loading || !asOf}
          className="rounded-md bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50 dark:bg-blue-600 dark:hover:bg-blue-500"
        >
          {loading ? <LoadingSpinner /> : 'Query Snapshot'}
        </button>
      </form>

      {error && <ErrorBanner error={error} />}
    </div>
  );
}

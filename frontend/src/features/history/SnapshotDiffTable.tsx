'use client';

import { useState } from 'react';
import { ApiError, fetchBeliefDetail } from '@/lib/api/client';
import type { BeliefDetailResponseDto, BeliefModelDto } from '@/lib/api/types';
import StatusBadge from '@/components/ui/StatusBadge';
import EmptyState from '@/components/ui/EmptyState';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { decodeReadableText, formatTemporalField, formatTimestampLocal, humanizeBeliefText, shortSymbol } from '@/lib/utils/identifiers';

interface Props {
  beliefs: BeliefModelDto[] | null;
}

const PAGE_SIZE = 25;

function LocalUtcCell({ value, kind }: { value: string | null | undefined; kind: 'start' | 'end' }) {
  if (!value) {
    return <span className="text-slate-600 dark:text-slate-300">{formatTemporalField(value, kind)}</span>;
  }
  const fmt = formatTimestampLocal(value);
  return (
    <div title={fmt.utc ? `UTC: ${fmt.utc}` : value} className="space-y-0.5">
      <div className="tabular-nums text-slate-800 dark:text-slate-100">{fmt.local}</div>
      {fmt.utc && <div className="font-mono text-[10px] text-slate-500 dark:text-slate-400">{fmt.utc}</div>}
    </div>
  );
}

export default function SnapshotDiffTable({ beliefs }: Props) {
  const [selectedDetail, setSelectedDetail] = useState<BeliefDetailResponseDto | null>(null);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [detailErr, setDetailErr] = useState<Error | ApiError | null>(null);
  const [statusOnly, setStatusOnly] = useState<'ALL' | 'CHANGED' | 'INVALIDATED' | 'HISTORICAL'>('ALL');
  const [page, setPage] = useState(0);

  async function inspectLineage(beliefId: string) {
    setLoadingId(beliefId);
    setDetailErr(null);
    try {
      setSelectedDetail(await fetchBeliefDetail(beliefId, { bypassCache: true }));
    } catch (e) {
      setDetailErr(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setLoadingId(null);
    }
  }

  if (beliefs === null) {
    return (
      <EmptyState
        heading="Select a snapshot preset or enter a date above"
        body="RI displays timestamps in your local timezone with canonical UTC underneath for reproducibility."
      />
    );
  }

  if (beliefs.length === 0) {
    return (
      <EmptyState
        heading="No belief records matched that query"
        body="Under Valid-Time mode, beliefs without an explicit start timestamp are omitted rather than invented. Switch to System-Time Snapshot to inspect recording history."
      />
    );
  }

  const currentCount = beliefs.filter((b) => !b.system_to).length;
  const historicalCount = beliefs.length - currentCount;
  const invalidatedCount = beliefs.filter((b) => b.status === 'INVALIDATED').length;
  const staleCount = beliefs.filter((b) => b.status === 'STALE').length;

  const filtered = beliefs.filter((b) => {
    if (statusOnly === 'INVALIDATED') return b.status === 'INVALIDATED';
    if (statusOnly === 'HISTORICAL') return Boolean(b.system_to);
    if (statusOnly === 'CHANGED') return b.status !== 'CURRENT' || Boolean(b.system_to);
    return true;
  });

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const slice = filtered.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);

  return (
    <div className="space-y-4">
      <div className="ri-surface flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums text-slate-700 dark:text-slate-200">
          <span><strong>{currentCount}</strong> current</span>
          <span><strong>{historicalCount}</strong> prior {historicalCount === 1 ? 'revision' : 'revisions'}</span>
          <span><strong>{invalidatedCount}</strong> invalidated</span>
          <span><strong>{staleCount}</strong> stale</span>
        </div>
        <div className="flex flex-wrap gap-1 rounded-lg bg-slate-900/[0.045] p-0.5 dark:bg-white/[0.06]">
          {([
            ['ALL', 'All'],
            ['CHANGED', 'Revised'],
            ['INVALIDATED', 'Invalidated'],
            ['HISTORICAL', 'Prior'],
          ] as const).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={statusOnly === key}
              onClick={() => { setStatusOnly(key); setPage(0); }}
              className={
                statusOnly === key
                  ? 'rounded-md bg-white px-2.5 py-1 font-semibold text-slate-900 shadow-sm dark:bg-slate-800 dark:text-slate-100'
                  : 'rounded-md px-2.5 py-1 font-medium text-slate-600 hover:text-slate-900 dark:text-slate-300'
              }
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="ri-surface overflow-hidden">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-900/[0.05] text-xs dark:divide-slate-100/[0.06]">
            <thead className="bg-[var(--color-surface-subtle)]">
              <tr>
                <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Belief Statement</th>
                <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Revision</th>
                <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Status</th>
                <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Valid Interval</th>
                <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Recorded At</th>
                <th className="px-4 py-2.5 text-right font-medium text-slate-600 dark:text-slate-300">Versions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-900/[0.04] dark:divide-slate-100/[0.05]">
              {slice.map((b, i) => {
                const isCurrentRow = b.system_to === null || b.system_to === undefined;
                return (
                  <tr key={`${b.belief_id}-${b.system_from}-${i}`} className="hover:bg-[var(--color-surface-subtle)]">
                    <td className="max-w-sm px-4 py-2.5">
                      <div className="font-medium text-slate-900 dark:text-slate-100">
                        {humanizeBeliefText(b.description, b.belief_id)}
                      </div>
                      <details className="mt-0.5 text-[10.5px] text-slate-500 dark:text-slate-400">
                        <summary className="cursor-pointer select-none hover:underline">Technical ID</summary>
                        <span className="font-mono break-all">{decodeReadableText(b.belief_id)}</span>
                      </details>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-slate-600 dark:text-slate-300">
                      {isCurrentRow ? 'Latest' : 'Prior'}
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5"><StatusBadge status={b.status} /></td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-slate-600 dark:text-slate-300">
                      {formatTemporalField(b.valid_from, 'start')} → {formatTemporalField(b.valid_to, 'end')}
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5">
                      <LocalUtcCell value={b.system_from} kind="start" />
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-right">
                      <button
                        type="button"
                        disabled={loadingId === b.belief_id}
                        onClick={() => void inspectLineage(b.belief_id)}
                        className="font-medium text-[var(--color-accent-text)] hover:underline disabled:opacity-50"
                      >
                        {loadingId === b.belief_id ? 'Loading…' : 'Compare'}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-900/[0.06] px-4 py-2.5 text-xs text-slate-600 dark:border-slate-100/[0.07] dark:text-slate-300">
          <span className="tabular-nums">
            Showing {safePage * PAGE_SIZE + 1}–{Math.min(filtered.length, safePage * PAGE_SIZE + PAGE_SIZE)} of {filtered.length}
          </span>
          <div className="flex items-center gap-2">
            <button type="button" disabled={safePage <= 0} onClick={() => setPage((p) => Math.max(0, p - 1))} className="ri-btn-secondary !py-1 !px-3 !text-xs">
              Previous
            </button>
            <span className="tabular-nums">Page {safePage + 1} / {totalPages}</span>
            <button type="button" disabled={safePage >= totalPages - 1} onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))} className="ri-btn-secondary !py-1 !px-3 !text-xs">
              Next
            </button>
          </div>
        </div>
      </div>

      {loadingId && <LoadingSpinner />}
      {detailErr && <ErrorBanner error={detailErr} />}

      {selectedDetail && (
        <div className="ri-surface p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Version Comparison: {decodeReadableText(shortSymbol(selectedDetail.belief.belief_id))}
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {selectedDetail.history.length} persisted {selectedDetail.history.length === 1 ? 'revision' : 'revisions'}
              </p>
            </div>
            <button type="button" onClick={() => setSelectedDetail(null)} className="ri-btn-secondary !py-1 !text-xs">
              Close
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-900/[0.06] text-xs dark:divide-slate-100/[0.07]">
              <thead>
                <tr>
                  <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Status</th>
                  <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Statement</th>
                  <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Recorded From</th>
                  <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Superseded At</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-900/[0.04] dark:divide-slate-100/[0.05]">
                {selectedDetail.history.map((row, idx) => (
                  <tr key={idx}>
                    <td className="px-3 py-2 whitespace-nowrap"><StatusBadge status={String(row['status'] ?? '')} /></td>
                    <td className="px-3 py-2 text-slate-700 dark:text-slate-300">{humanizeBeliefText(String(row['description'] ?? ''), selectedDetail.belief.belief_id)}</td>
                    <td className="px-3 py-2 whitespace-nowrap"><LocalUtcCell value={String(row['system_from'] ?? '')} kind="start" /></td>
                    <td className="px-3 py-2 whitespace-nowrap"><LocalUtcCell value={row['system_to'] as string | null} kind="end" /></td>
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

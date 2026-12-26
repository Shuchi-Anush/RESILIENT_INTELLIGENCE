'use client';

import { useEffect, useMemo, useState, useCallback, useRef } from 'react';
import Link from 'next/link';
import { fetchAssertions, ApiError } from '@/lib/api/client';
import type { AssertionModelDto } from '@/lib/api/types';
import AssertionFilterBar, { type FilterValues } from './AssertionFilterBar';
import SupportRecordsDrawer from './SupportRecordsDrawer';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import EmptyState from '@/components/ui/EmptyState';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import { decodeReadableText, formatReadableEvidence, parseSourceLineNumber } from '@/lib/utils/identifiers';

type TabId = 'assertions' | 'breakdown';
const PAGE_SIZE = 25;

export default function AssertionTable({ initialSourceFile = '' }: { initialSourceFile?: string }) {
  const { openSource } = useSourceDrawer();
  const [assertions, setAssertions] = useState<AssertionModelDto[] | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<AssertionModelDto | null>(null);
  const [tab, setTab] = useState<TabId>('assertions');
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState<FilterValues>({
    sourceFile: initialSourceFile,
    kind: '',
    search: '',
    tier: '',
  });
  const filterRef = useRef(filter);

  useEffect(() => {
    filterRef.current = filter;
  }, [filter]);

  useEffect(() => {
    let active = true;
    fetchAssertions(filter.sourceFile || undefined, filter.kind || undefined, { bypassCache: true })
      .then((data) => {
        if (active) {
          setAssertions(data);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [filter.sourceFile, filter.kind]);

  const handleFilter = useCallback((f: FilterValues) => {
    setPage(0);
    setFilter((prev) => {
      if (
        prev.sourceFile === f.sourceFile &&
        prev.kind === f.kind &&
        prev.search === f.search &&
        prev.tier === f.tier
      ) {
        return prev;
      }
      return f;
    });
  }, []);

  const retryLoad = useCallback(() => {
    setLoading(true);
    const f = filterRef.current;
    fetchAssertions(f.sourceFile || undefined, f.kind || undefined, { bypassCache: true })
      .then((data) => {
        setAssertions(data);
        setError(null);
      })
      .catch((e: unknown) => {
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  const availableKinds = useMemo(
    () => Array.from(new Set((assertions ?? []).map((a) => a.kind).filter(Boolean))).sort(),
    [assertions],
  );
  const availableTiers = useMemo(
    () => Array.from(new Set((assertions ?? []).map((a) => a.confidence_tier).filter(Boolean))).sort(),
    [assertions],
  );

  const visibleAssertions = useMemo(() => {
    const q = filter.search.trim().toLowerCase();
    return (assertions ?? []).filter((a) => {
      if (filter.tier && a.confidence_tier !== filter.tier) return false;
      if (!q) return true;
      return `${a.evidence_id} ${a.label} ${a.predicate} ${a.object_label} ${a.source_file}`
        .toLowerCase()
        .includes(q);
    });
  }, [assertions, filter.search, filter.tier]);

  const breakdown = useMemo(() => {
    const byKind = new Map<string, number>();
    const byTier = new Map<string, number>();
    const byOrigin = new Map<string, number>();
    let uncalibrated = 0;
    for (const a of visibleAssertions) {
      byKind.set(a.kind, (byKind.get(a.kind) ?? 0) + 1);
      byTier.set(a.confidence_tier, (byTier.get(a.confidence_tier) ?? 0) + 1);
      byOrigin.set(a.upstream_origin, (byOrigin.get(a.upstream_origin) ?? 0) + 1);
      if (!a.confidence_calibrated) uncalibrated += 1;
    }
    return { byKind, byTier, byOrigin, uncalibrated };
  }, [visibleAssertions]);

  const totalPages = Math.max(1, Math.ceil(visibleAssertions.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const slice = visibleAssertions.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Evidence views" className="inline-flex rounded-lg bg-slate-900/[0.045] p-1 dark:bg-white/[0.06]">
          {(
            [
              ['assertions', `Assertions (${visibleAssertions.length})`],
              ['breakdown', 'Distribution'],
            ] as Array<[TabId, string]>
          ).map(([t, label]) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={
                tab === t
                  ? 'rounded-md bg-white px-3 py-1.5 text-[13px] font-semibold text-slate-900 shadow-sm dark:bg-slate-800 dark:text-slate-100'
                  : 'rounded-md px-3 py-1.5 text-[13px] font-medium text-slate-600 hover:text-slate-900 dark:text-slate-300'
              }
            >
              {label}
            </button>
          ))}
        </div>

        {/* ONE calm calibration note replaces 115 repeated amber warning pills! */}
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Confidence tiers (<span className="font-medium text-slate-700 dark:text-slate-200">EXTRACTED</span> /{' '}
          <span className="font-medium text-slate-700 dark:text-slate-200">INFERRED</span>) are structural extraction tags — uncalibrated, not probabilities.
        </p>
      </div>

      {tab === 'breakdown' && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {[
            ['By Assertion Kind', breakdown.byKind],
            ['By Confidence Tier', breakdown.byTier],
            ['By Origin', breakdown.byOrigin],
          ].map(([title, m]) => (
            <div key={String(title)} className="ri-surface p-4 space-y-2">
              <h3 className="text-xs font-semibold tracking-wide text-slate-500 dark:text-slate-400">
                {String(title)}
              </h3>
              <dl className="space-y-1.5 text-xs">
                {Array.from((m as Map<string, number>).entries()).map(([k, v]) => (
                  <div key={k} className="flex justify-between">
                    <dt className="text-slate-700 dark:text-slate-200">{k || 'unspecified'}</dt>
                    <dd className="tabular-nums font-semibold text-slate-900 dark:text-slate-100">{v}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      )}

      {tab === 'assertions' && (
        <>
          <AssertionFilterBar
            key={initialSourceFile}
            initialSourceFile={initialSourceFile}
            availableKinds={availableKinds}
            availableTiers={availableTiers}
            onFilter={handleFilter}
          />

          {loading && (
            <div className="flex items-center gap-2 py-4">
              <LoadingSpinner />
              <span className="text-sm text-slate-500 dark:text-slate-400">Loading canonical assertions…</span>
            </div>
          )}
          {!loading && error && <ErrorBanner error={error} onRetry={retryLoad} />}
          {!loading && !error && visibleAssertions.length === 0 && (
            <EmptyState heading="No assertions match current filter" body="Adjust the filter or index a repository to populate evidence." />
          )}
          {!loading && !error && slice.length > 0 && (
            <div className="ri-surface overflow-hidden">
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-900/[0.05] text-[13px] dark:divide-slate-100/[0.06]">
                  <thead className="bg-[var(--color-surface-subtle)] text-xs">
                    <tr>
                      <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Evidence Statement</th>
                      <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Source</th>
                      <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Relation</th>
                      <th className="px-4 py-2.5 text-left font-medium text-slate-600 dark:text-slate-300">Tier</th>
                      <th className="px-4 py-2.5 text-right font-medium text-slate-600 dark:text-slate-300">Sites</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-900/[0.04] dark:divide-slate-100/[0.05]">
                    {slice.map((a) => {
                      const fmt = formatReadableEvidence(a);
                      const cleanFile = decodeReadableText(a.source_file);
                      const beliefLink = `/knowledge?select=${encodeURIComponent(`${a.kind}:${a.evidence_id}`)}`;
                      const occCount = Math.max(a.support_records.length, a.source_locations.length, 1);
                      return (
                        <tr
                          key={a.evidence_id}
                          onClick={() => setSelected(a)}
                          className="cursor-pointer transition-colors hover:bg-[var(--color-surface-subtle)]"
                        >
                          <td className="max-w-md px-4 py-2.5">
                            <div className="font-medium text-slate-900 dark:text-slate-100">
                              {decodeReadableText(fmt.readableTitle)}
                            </div>
                            <Link
                              href={beliefLink}
                              prefetch={false}
                              onClick={(ev) => ev.stopPropagation()}
                              className="text-xs font-medium text-[var(--color-accent-text)] hover:underline"
                            >
                              Trace in Knowledge →
                            </Link>
                          </td>
                          <td className="px-4 py-2.5 text-xs">
                            {cleanFile ? (
                              <button
                                type="button"
                                onClick={(ev) => {
                                  ev.stopPropagation();
                                  openSource(cleanFile, parseSourceLineNumber(a.source_locations[0]));
                                }}
                                className="font-mono text-left text-[var(--color-accent-text)] hover:underline"
                              >
                                {cleanFile}{a.source_locations[0] ? `:${a.source_locations[0]}` : ''}
                              </button>
                            ) : (
                              <span className="text-slate-400">—</span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 text-xs text-slate-700 dark:text-slate-300">
                            {fmt.readablePredicate}
                          </td>
                          <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-300">
                            {a.confidence_tier}
                          </td>
                          <td className="px-4 py-2.5 text-right text-xs tabular-nums text-slate-600 dark:text-slate-300">
                            {occCount}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-900/[0.06] px-4 py-2.5 text-xs text-slate-600 dark:border-slate-100/[0.07] dark:text-slate-300">
                <span className="tabular-nums">
                  Showing {safePage * PAGE_SIZE + 1}–{Math.min(visibleAssertions.length, safePage * PAGE_SIZE + PAGE_SIZE)} of {visibleAssertions.length}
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
          )}
        </>
      )}

      <SupportRecordsDrawer assertion={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { ApiError, fetchGraphifyArchitecture } from '@/lib/api/client';
import type { ArchitectureDto, GraphifyOperation } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import EmptyState from '@/components/ui/EmptyState';
import { formatRiTerm } from '@/lib/utils/identifiers';
import { renderSafeInlineMarkdown } from '@/lib/utils/safeInlineMarkdown';

function SafeReportPreview({ markdown }: { markdown: string }) {
  const [rawView, setRawView] = useState(false);
  const cleaned = formatRiTerm(markdown);
  const lines = cleaned.split(/\r?\n/);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-slate-600 dark:text-slate-300">
          {lines.length} lines generated from the committed repository snapshot
        </span>
        <button
          type="button"
          onClick={() => setRawView((v) => !v)}
          className="rounded border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          {rawView ? 'Formatted report' : 'Raw Markdown'}
        </button>
      </div>
      {rawView ? (
        <pre tabIndex={0} aria-label="Raw architecture report" className="overflow-x-auto whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-4 font-mono text-xs text-slate-800 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200">
          {markdown}
        </pre>
      ) : (
        <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200">
          {lines.map((line, idx) => {
            const t = line.trim();
            if (!t) return <div key={idx} className="h-1" />;
            if (/^-{3,}$/.test(t)) return <hr key={idx} className="my-2 border-slate-200 dark:border-slate-800" />;
            if (t.startsWith('> ')) {
              return <blockquote key={idx} className="border-l-2 border-slate-300 pl-3 italic text-slate-600 dark:border-slate-700 dark:text-slate-300">{renderSafeInlineMarkdown(t.slice(2))}</blockquote>;
            }
            if (t.startsWith('# ')) {
              return <h3 key={idx} className="pt-2 text-base font-semibold text-slate-900 dark:text-slate-100">{renderSafeInlineMarkdown(t.slice(2))}</h3>;
            }
            if (t.startsWith('## ')) {
              return <h4 key={idx} className="pt-2 text-xs font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200">{renderSafeInlineMarkdown(t.slice(3))}</h4>;
            }
            if (t.startsWith('### ')) {
              return <h5 key={idx} className="pt-1.5 text-sm font-semibold text-slate-800 dark:text-slate-200">{renderSafeInlineMarkdown(t.slice(4))}</h5>;
            }
            if (t.startsWith('- ') || t.startsWith('* ')) {
              const body = t.slice(2).replace(/^\*\*(.+\?)\*\*$/, '$1');
              const qMatch = /^["“]?([^"”]+\?)["”]?$/.exec(body.trim());
              if (qMatch && qMatch[1]) {
                return (
                  <div key={idx} className="pl-4 text-xs leading-relaxed before:mr-1.5 before:content-['•']">
                    <Link href={`/ask?q=${encodeURIComponent(qMatch[1].replace(/\x60/g, ''))}`} prefetch={false} className="font-medium text-[var(--color-accent-text)] hover:underline">
                      {renderSafeInlineMarkdown(qMatch[1])}
                    </Link>
                  </div>
                );
              }
              return <div key={idx} className="pl-4 text-xs leading-relaxed before:mr-1.5 before:content-['•']">{renderSafeInlineMarkdown(body)}</div>;
            }
            if (/^_.*_$/.test(t) && t.length > 2) {
              return <p key={idx} className="text-xs italic leading-relaxed text-slate-600 dark:text-slate-300">{renderSafeInlineMarkdown(t.slice(1, -1))}</p>;
            }
            return <p key={idx} className="text-xs leading-relaxed">{renderSafeInlineMarkdown(t)}</p>;
          })}
        </div>
      )}
    </div>
  );
}

interface Props {
  reportMarkdown: string | null;
  onInspectSymbol?: (op: GraphifyOperation, symbol: string) => void;
}

export default function ArchitectureInsightsPanel({ reportMarkdown, onInspectSymbol }: Props) {
  const [arch, setArch] = useState<ArchitectureDto | null>(null);
  const [selectedCommunity, setSelectedCommunity] = useState<number | null>(null);
  const [communityMembers, setCommunityMembers] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMembers, setLoadingMembers] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);

  useEffect(() => {
    let active = true;
    fetchGraphifyArchitecture(null, { bypassCache: true })
      .then((data) => {
        if (!active) return;
        setArch(data);
        setError(null);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  async function selectCommunity(cid: number) {
    setSelectedCommunity(cid);
    setLoadingMembers(true);
    try {
      const detail = await fetchGraphifyArchitecture(cid, { bypassCache: true });
      setCommunityMembers(detail.members);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setLoadingMembers(false);
    }
  }

  if (loading) return <LoadingSpinner />;
  if (error) return <ErrorBanner error={error} />;
  if (!arch) return <EmptyState heading="Architecture summary unavailable" />;

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-2 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
            Structural Snapshot
          </h2>
          <dl className="grid grid-cols-2 gap-y-1 text-xs">
            <dt className="text-slate-500 dark:text-slate-400">Nodes / Edges</dt>
            <dd className="tabular-nums font-semibold text-slate-900 dark:text-slate-100">{arch.nodes} / {arch.edges}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Directed edges</dt>
            <dd className="text-slate-700 dark:text-slate-300">{arch.directed ? 'Yes' : 'Direction tags preserved'}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Snapshot</dt>
            <dd className="tabular-nums text-slate-700 dark:text-slate-300">#{arch.snapshot.snapshot_sequence}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Grouping</dt>
            <dd className="text-slate-700 dark:text-slate-300">{arch.communities.length} communities</dd>
          </dl>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-2 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
            Node Types
          </h2>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(arch.node_types).map(([k, v]) => (
              <span
                key={k}
                className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs tabular-nums text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                {k || 'untyped'}: {v}
              </span>
            ))}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-2 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
            Relationship Breakdown
          </h2>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(arch.relationships).map(([k, v]) => (
              <span
                key={k}
                className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs tabular-nums text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                {k.replace(/_/g, ' ')}: {v}
              </span>
            ))}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Communities ({arch.communities.length})
          </h2>
          <ul className="space-y-2 text-xs">
            {arch.communities.map((c) => {
              const active = selectedCommunity === c.id;
              return (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => { void selectCommunity(c.id); }}
                    className={[
                      'w-full rounded-md border p-2.5 text-left transition-colors',
                      active
                        ? 'border-blue-500 bg-blue-50 dark:border-blue-500 dark:bg-blue-950/40'
                        : 'border-slate-200 bg-slate-50 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-800/60 dark:hover:bg-slate-800',
                    ].join(' ')}
                  >
                    <div className="flex items-center justify-between gap-2 font-semibold text-slate-900 dark:text-slate-100">
                      <span>{c.label}</span>
                      <span className="tabular-nums text-[11px]">{c.member_count} nodes</span>
                    </div>
                    <div className="mt-1 text-slate-600 dark:text-slate-300">
                      Hub: <span className="font-mono">{c.hub_label}</span> · cohesion {c.cohesion.toFixed(2)}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>

          {selectedCommunity !== null && (
            <div className="rounded border border-slate-200 bg-slate-50 p-2.5 text-xs space-y-1.5 dark:border-slate-800 dark:bg-slate-950">
              <div className="font-semibold text-slate-700 dark:text-slate-200">
                Community {selectedCommunity} Members ({loadingMembers ? '…' : communityMembers.length})
              </div>
              <ul className="space-y-1 font-mono text-[11px]">
                {communityMembers.map((mid) => (
                  <li key={mid} className="flex items-center justify-between gap-2">
                    <span className="truncate text-slate-700 dark:text-slate-300">{mid}</span>
                    {onInspectSymbol && (
                      <button
                        type="button"
                        onClick={() => onInspectSymbol('explain', mid)}
                        className="shrink-0 font-sans font-medium text-blue-700 hover:underline dark:text-blue-300"
                      >
                        Explain
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-4 dark:border-slate-800 dark:bg-slate-900">
          <div>
            <h2 className="mb-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
              Architectural Hubs ({arch.highly_connected.length})
            </h2>
            {arch.highly_connected.length === 0 ? (
              <p className="text-xs text-slate-600 dark:text-slate-300">None reported.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {arch.highly_connected.map((hn, i) => (
                  <li key={String(hn.id ?? i)} className="flex items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 dark:border-slate-800 dark:bg-slate-800/50">
                    <span className="truncate font-mono text-slate-900 dark:text-slate-100">
                      {String(hn.label ?? hn.id ?? '')}
                    </span>
                    <div className="flex shrink-0 items-center gap-2">
                      <span className="tabular-nums text-slate-600 dark:text-slate-300">{String(hn.degree ?? '?')} links</span>
                      {onInspectSymbol && hn.id && (
                        <>
                          <button
                            type="button"
                            onClick={() => onInspectSymbol('def', String(hn.label ?? hn.id))}
                            className="font-medium text-blue-700 hover:underline dark:text-blue-300"
                          >
                            Source
                          </button>
                          <button
                            type="button"
                            onClick={() => onInspectSymbol('affected', String(hn.id))}
                            className="font-medium text-blue-700 hover:underline dark:text-blue-300"
                          >
                            Impact
                          </button>
                        </>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h2 className="mb-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
              Notable Cross-File Links ({arch.surprising_connections.length})
            </h2>
            {arch.surprising_connections.length === 0 ? (
              <p className="text-xs text-slate-600 dark:text-slate-300">None detected for this snapshot.</p>
            ) : (
              <ul className="space-y-1.5 text-xs">
                {arch.surprising_connections.map((sc, i) => (
                  <li key={i} className="rounded border border-slate-200 bg-slate-50 p-2 dark:border-slate-800 dark:bg-slate-800/50">
                    <div className="font-mono text-slate-800 dark:text-slate-200">
                      {String(sc.source ?? '')} → [{String(sc.relation ?? '')}] → {String(sc.target ?? '')}
                    </div>
                    {sc.why && <div className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-300">{String(sc.why)}</div>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>

      <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
        <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
          Architecture Report
        </h2>
        {reportMarkdown ? (
          <SafeReportPreview markdown={reportMarkdown} />
        ) : (
          <p className="text-xs text-slate-600 dark:text-slate-300">Architecture report unavailable for this snapshot.</p>
        )}
      </section>
    </div>
  );
}

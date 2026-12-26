'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { FileCode2 } from 'lucide-react';
import { fetchBeliefDetail, fetchDerivedBeliefDetail, ApiError } from '@/lib/api/client';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import type {
  BeliefDetailResponseDto,
  DependencyGraphNodeDto,
  DerivedBeliefDetailDto,
} from '@/lib/api/types';
import StatusBadge from '@/components/ui/StatusBadge';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import {
  decodeReadableText,
  describeDerivedRule,
  formatReadableEvidence,
  formatTemporalField,
  formatTimestampLocal,
  humanizeBeliefText,
  parseSourceLineNumber,
  shortSymbol,
} from '@/lib/utils/identifiers';

interface Props {
  selectedNodeId: string | null;
  nodeMap: Map<string, DependencyGraphNodeDto>;
  onSelectNode?: (id: string) => void;
  onFocusLineage?: (id: string) => void;
  onExpandAdjacent?: (nodeId: string, direction: 'parents' | 'dependents') => void;
}

interface LoadedNodeDetail {
  forId: string;
  detail: BeliefDetailResponseDto | null;
  derived: DerivedBeliefDetailDto | null;
  error: Error | ApiError | null;
}

export default function NodeDetailSidebar({
  selectedNodeId,
  nodeMap,
  onSelectNode,
  onFocusLineage,
  onExpandAdjacent,
}: Props) {
  const { openSource } = useSourceDrawer();
  const [loaded, setLoaded] = useState<LoadedNodeDetail | null>(null);

  const selectedNode = selectedNodeId ? nodeMap.get(selectedNodeId) : undefined;
  const beliefId = selectedNode?.type === 'belief' ? selectedNode.full_id : null;

  useEffect(() => {
    if (!selectedNodeId || !beliefId) return;
    let active = true;
    const targetId = selectedNodeId;
    const maybeDerived =
      beliefId.startsWith('derived:') ||
      (Boolean(selectedNode?.rule_id) && !beliefId.startsWith('component:'));
    Promise.all([
      fetchBeliefDetail(beliefId, { bypassCache: true }),
      maybeDerived ? fetchDerivedBeliefDetail(beliefId, { bypassCache: true }).catch(() => null) : Promise.resolve(null),
    ])
      .then(([detail, derived]) => {
        if (active) setLoaded({ forId: targetId, detail, derived, error: null });
      })
      .catch((e: unknown) => {
        if (active) setLoaded({ forId: targetId, detail: null, derived: null, error: e instanceof Error ? e : new Error(String(e)) });
      });
    return () => { active = false; };
  }, [selectedNodeId, beliefId, selectedNode?.rule_id]);

  if (!selectedNodeId) {
    return (
      <div className="flex h-full items-center justify-center p-5 text-center text-sm text-slate-500 dark:text-slate-400">
        Select any belief or evidence node to inspect its source support and provenance.
      </div>
    );
  }

  if (selectedNode && selectedNode.type !== 'belief') {
    const readable = formatReadableEvidence({
      label: selectedNode.subject_label ?? (selectedNode.object_label ? undefined : selectedNode.label),
      subject_id: selectedNode.subject_id ?? undefined,
      predicate: selectedNode.predicate ?? undefined,
      object_label: selectedNode.object_label ?? undefined,
      object_id: selectedNode.object_id ?? undefined,
      source_file: selectedNode.file ?? undefined,
    });
    const locations =
      selectedNode.source_locations && selectedNode.source_locations.length > 0
        ? selectedNode.source_locations
        : selectedNode.source_location
          ? [selectedNode.source_location]
          : [];
    const records = selectedNode.support_records ?? [];
    const siteCount = selectedNode.support_record_count ?? selectedNode.support_count ?? records.length;
    const cleanFile = decodeReadableText(selectedNode.file);

    return (
      <div className="space-y-4 p-4 text-xs">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-semibold tracking-wide text-slate-500 dark:text-slate-400">
            Evidence Assertion
          </h2>
          {selectedNode.kind && <StatusBadge status={selectedNode.kind} />}
        </div>

        <div className="text-[15px] font-semibold leading-snug text-slate-900 dark:text-slate-100">
          {decodeReadableText(selectedNode.subject_label ? readable.readableTitle : selectedNode.label)}
        </div>

        <p className="text-slate-600 dark:text-slate-300">
          {siteCount || 1} extraction site{(siteCount || 1) === 1 ? '' : 's'} · confidence tag{' '}
          <span className="font-medium text-slate-800 dark:text-slate-100">{selectedNode.confidence_tier ?? 'UNSPECIFIED'}</span>
          {selectedNode.confidence_calibrated ? '' : ' (structural, not a probability)'}
        </p>

        {cleanFile && (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => openSource(cleanFile, parseSourceLineNumber(locations[0]))}
              className="ri-btn-secondary !py-1 !px-2.5 !text-xs"
            >
              <FileCode2 size={13} aria-hidden /> Open {cleanFile}{locations[0] ? `:${locations[0]}` : ''}
            </button>
            <Link
              href={`/evidence?source_file=${encodeURIComponent(cleanFile)}`}
              prefetch={false}
              className="ri-btn-ghost !py-1 !px-2 !text-xs text-[var(--color-accent-text)]"
            >
              Evidence table →
            </Link>
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          {onExpandAdjacent && (
            <button type="button" onClick={() => onExpandAdjacent(selectedNodeId, 'dependents')} className="ri-btn-ghost !py-1 !px-2 !text-xs">
              + Dependents
            </button>
          )}
          {onFocusLineage && (
            <button type="button" onClick={() => onFocusLineage(selectedNodeId)} className="ri-btn-ghost !py-1 !px-2 !text-xs">
              Center lineage
            </button>
          )}
        </div>

        <details className="text-[11px] text-slate-500 dark:text-slate-400">
          <summary className="cursor-pointer select-none hover:underline">Technical details &amp; canonical ID</summary>
          <p className="mt-1 font-mono break-all">{decodeReadableText(selectedNode.full_id || selectedNode.id)}</p>
        </details>
      </div>
    );
  }

  const isLoading = loaded === null || loaded.forId !== selectedNodeId;
  if (isLoading) return <div className="p-4"><LoadingSpinner /></div>;
  if (loaded.error) return <div className="p-4"><ErrorBanner error={loaded.error} /></div>;
  if (!loaded.detail) return null;

  const { belief, supporting_assertions, parent_beliefs, downstream_beliefs, history, explanation } = loaded.detail;
  const drv = loaded.derived;
  const isPending = Boolean(drv?.pending_revalidation || belief.pending_revalidation);
  const ruleInfo = describeDerivedRule(drv?.rule_id ?? selectedNode?.rule_id ?? (belief.evidence_ids.length > 0 ? 'DIRECT_EXACT' : null), drv?.params);
  const titleText = decodeReadableText(shortSymbol(belief.belief_id)).replace(/^coupled:/, '');
  const recordedFmt = formatTimestampLocal(belief.system_from);

  return (
    <div className="space-y-4 p-4 text-xs">
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold tracking-wide text-slate-500 dark:text-slate-400">
            {drv ? 'Derived Belief' : 'Base Belief'}
          </h2>
          <div className="flex items-center gap-1.5">
            <StatusBadge status={belief.status} />
            {drv && !isPending && <StatusBadge status={drv.research_state} />}
            {isPending && <StatusBadge status="PENDING" />}
          </div>
        </div>
        <div className="text-[15px] font-semibold leading-snug text-slate-900 dark:text-slate-100 break-words">
          {titleText}
        </div>
        <p className="text-[13px] leading-relaxed text-slate-700 dark:text-slate-200">
          {humanizeBeliefText(belief.description, belief.belief_id)}
        </p>
      </div>

      <div className="ri-surface-subtle p-3 space-y-1">
        <div className="font-semibold text-slate-800 dark:text-slate-100">
          {ruleInfo.title}{drv ? ` · v${drv.version}` : ''}
        </div>
        <p className="leading-relaxed text-slate-600 dark:text-slate-300">{ruleInfo.semantics}</p>
        {drv && (
          <p className="pt-1 text-slate-500 dark:text-slate-400">
            Active supports:{' '}
            <strong className="text-slate-800 dark:text-slate-100">{drv.active_supports.length}</strong>{' '}
            {drv.active_supports.length > drv.evidence_ids.length
              ? `(${drv.evidence_ids.length} anchor + ${drv.active_supports.length - drv.evidence_ids.length} rule-matched)`
              : `of ${drv.evidence_ids.length} declared`}
          </p>
        )}
      </div>

      <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 text-xs">
        <dt className="text-slate-500 dark:text-slate-400">Recorded</dt>
        <dd className="tabular-nums text-slate-800 dark:text-slate-200" title={recordedFmt.utc}>{recordedFmt.local}</dd>
        <dt className="text-slate-500 dark:text-slate-400">Valid from</dt>
        <dd className="text-slate-700 dark:text-slate-300">{formatTemporalField(belief.valid_from, 'start')}</dd>
        <dt className="text-slate-500 dark:text-slate-400">Revisions</dt>
        <dd className="tabular-nums text-slate-700 dark:text-slate-300">
          {history.length} ·{' '}
          <Link href="/timeline" prefetch={false} className="text-[var(--color-accent-text)] hover:underline">
            Timeline →
          </Link>
        </dd>
      </dl>

      {supporting_assertions.length > 0 && (
        <div className="space-y-2">
          <p className="font-semibold text-slate-700 dark:text-slate-200">
            Supporting Evidence ({supporting_assertions.length})
          </p>
          <ul className="space-y-1.5">
            {supporting_assertions.map((sa) => {
              const fmt = formatReadableEvidence(sa);
              const cleanFile = decodeReadableText(sa.source_file);
              return (
                <li key={sa.evidence_id} className="rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 space-y-1">
                  <div className="font-medium text-slate-900 dark:text-slate-100">{decodeReadableText(fmt.readableTitle)}</div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500 dark:text-slate-400">
                    <span>{sa.support_records.length} site{sa.support_records.length === 1 ? '' : 's'} · {sa.confidence_tier}</span>
                    {cleanFile && (
                      <button
                        type="button"
                        onClick={() => openSource(cleanFile, parseSourceLineNumber(sa.source_locations[0]))}
                        className="font-medium text-[var(--color-accent-text)] hover:underline"
                      >
                        Open {cleanFile}{sa.source_locations[0] ? `:${sa.source_locations[0]}` : ''}
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {(parent_beliefs.length > 0 || downstream_beliefs.length > 0) && (
        <div className="space-y-2">
          {parent_beliefs.length > 0 && (
            <div className="space-y-1">
              <p className="font-semibold text-slate-700 dark:text-slate-200">Depends on ({parent_beliefs.length})</p>
              <ul className="space-y-1">
                {parent_beliefs.map((p) => (
                  <li key={p.belief_id}>
                    <button
                      type="button"
                      onClick={() => onSelectNode?.('belief:' + p.belief_id)}
                      className="text-left text-[var(--color-accent-text)] hover:underline"
                    >
                      {decodeReadableText(shortSymbol(p.belief_id))} ({p.status})
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {downstream_beliefs.length > 0 && (
            <div className="space-y-1">
              <p className="font-semibold text-slate-700 dark:text-slate-200">Supports downstream ({downstream_beliefs.length})</p>
              <ul className="space-y-1">
                {downstream_beliefs.map((db) => (
                  <li key={db.belief_id}>
                    <button
                      type="button"
                      onClick={() => onSelectNode?.('belief:' + db.belief_id)}
                      className="text-left text-[var(--color-accent-text)] hover:underline"
                    >
                      {decodeReadableText(shortSymbol(db.belief_id))} ({db.status})
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <details className="border-t border-slate-900/[0.06] pt-2.5 text-[11px] text-slate-500 dark:border-slate-100/[0.07] dark:text-slate-400">
        <summary className="cursor-pointer select-none hover:underline">Technical details &amp; explanation</summary>
        <div className="mt-2 space-y-1.5">
          <p className="font-mono break-all">{decodeReadableText(belief.belief_id)}</p>
          <p>Ordinal status weight: {belief.confidence.toFixed(2)} (uncalibrated indicator, not a probability)</p>
          {(drv?.explanation || explanation) && <p>{decodeReadableText(drv?.explanation ?? explanation)}</p>}
        </div>
      </details>
    </div>
  );
}

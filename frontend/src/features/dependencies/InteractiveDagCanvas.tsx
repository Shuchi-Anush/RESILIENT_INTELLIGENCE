'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ApiError,
  fetchDependencyAdjacent,
  fetchDependencyInventory,
  fetchDependencyLineage,
  fetchDependencySummary,
} from '@/lib/api/client';
import type {
  DependencyGraphEdgeDto,
  DependencyGraphNodeDto,
  DependencyInventoryDto,
  DependencyLineageDto,
  DependencySummaryDto,
} from '@/lib/api/types';
import { graphLayout, type NodePosition } from './graphLayout';
import NodeDetailSidebar from './NodeDetailSidebar';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import EmptyState from '@/components/ui/EmptyState';
import StatusBadge from '@/components/ui/StatusBadge';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { decodeReadableText, formatReadableEvidence, humanizeBeliefText, shortSymbol } from '@/lib/utils/identifiers';

function formatNodeDisplayLabel(node?: DependencyGraphNodeDto): string {
  if (!node) return '';
  if (node.type !== 'belief' && (node.predicate || node.object_label || node.subject_label)) {
    const pred = (node.predicate ?? '').trim();
    const obj = decodeReadableText(node.object_label || shortSymbol(node.object_id ?? '')).replace(/\(\)$/, '');
    const subj = decodeReadableText(node.subject_label || shortSymbol(node.subject_id ?? '')).replace(/\(\)$/, '');
    if (pred === 'exists') return `exists: ${subj || decodeReadableText(node.file ?? node.label)}`;
    if (pred === 'imports_from' && obj) return `imports ${obj}`;
    if (pred === 'imports' && obj) return `imports ${obj}`;
    if (pred === 'calls' && obj) return `calls ${obj}`;
    if (pred === 'contains' && obj) return `contains ${obj}`;
    if (pred === 'method' && obj) return `method ${obj}`;
    return decodeReadableText(
      formatReadableEvidence({
        label: node.subject_label ?? (node.object_label ? undefined : node.label),
        subject_id: node.subject_id ?? undefined,
        predicate: node.predicate ?? undefined,
        object_label: node.object_label ?? undefined,
        object_id: node.object_id ?? undefined,
        source_file: node.file ?? undefined,
      }).readableTitle,
    );
  }
  if (node.type === 'belief') {
    const rawSym = decodeReadableText(shortSymbol(node.full_id || node.label));
    if (node.full_id.startsWith('derived:')) {
      const ruleShort = node.rule_id ? node.rule_id.split('_')[0] : null;
      const cleanName = rawSym
        .replace(/^coupled:/, '')
        .replace(/^R\d+_[A-Z_]+:/, '')
        .replace(/^derived:/, '');
      const pretty = cleanName && !/^R\d+_/.test(cleanName)
        ? cleanName
        : decodeReadableText(node.label).replace(/^derived:/, '');
      return ruleShort ? `${pretty} · ${ruleShort}` : pretty;
    }
    return rawSym.replace(/^(?:dependency|coupled):/, '');
  }
  return decodeReadableText(node.label);
}

const NODE_W = 186;
const NODE_H = 48;
const EV_W = 186;
const EV_H = 42;
const EV_POINT = 13;
const PADDING = 40;
const MAX_INTERACTIVE_NODES = 96;

function truncate(s: string, n: number): string {
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}

function beliefPalette(status: string | undefined, dark: boolean): { fill: string; stroke: string; text: string } {
  const u = (status ?? '').toUpperCase();
  if (u === 'CURRENT') {
    return dark
      ? { fill: '#0b2f24', stroke: '#34d399', text: '#d1fae5' }
      : { fill: '#ecfdf5', stroke: '#059669', text: '#064e3b' };
  }
  if (u === 'STALE') {
    return dark
      ? { fill: '#3a2709', stroke: '#fbbf24', text: '#fef3c7' }
      : { fill: '#fffbeb', stroke: '#d97706', text: '#78350f' };
  }
  if (u === 'INVALIDATED') {
    return dark
      ? { fill: '#3b1116', stroke: '#f87171', text: '#fee2e2' }
      : { fill: '#fef2f2', stroke: '#dc2626', text: '#7f1d1d' };
  }
  return dark
    ? { fill: '#1e293b', stroke: '#64748b', text: '#e2e8f0' }
    : { fill: '#f1f5f9', stroke: '#64748b', text: '#0f172a' };
}

export default function InteractiveDagCanvas() {
  const [summary, setSummary] = useState<DependencySummaryDto | null>(null);
  const [graph, setGraph] = useState<DependencyLineageDto | null>(null);
  const [inventory, setInventory] = useState<DependencyInventoryDto | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [expanding, setExpanding] = useState(false);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [offset, setOffset] = useState(0);
  const [depth, setDepth] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [darkTheme, setDarkTheme] = useState(false);
  const [reloadEpoch, setReloadEpoch] = useState(0);
  const [adjacentOffsets, setAdjacentOffsets] = useState<{ parents: number | null; dependents: number | null }>({
    parents: 0,
    dependents: 0,
  });
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{ active: boolean; startX: number; startY: number; scrollL: number; scrollT: number }>({
    active: false,
    startX: 0,
    startY: 0,
    scrollL: 0,
    scrollT: 0,
  });

  useEffect(() => {
    const sync = () => setDarkTheme(document.documentElement.classList.contains('dark'));
    sync();
    window.addEventListener('ri-theme-change', sync);
    return () => window.removeEventListener('ri-theme-change', sync);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const params = new URLSearchParams({ q: search, offset: String(offset), limit: '24' });
        if (statusFilter === 'EVIDENCE') params.set('kind', 'evidence');
        else if (statusFilter !== 'ALL') params.set('status', statusFilter);

        const [sumRes, page] = await Promise.all([
          fetchDependencySummary(controller.signal).catch(() => null),
          fetchDependencyInventory(params, controller.signal),
        ]);

        const deepLink = !search && statusFilter === 'ALL' && offset === 0
          ? new URLSearchParams(window.location.search).get('select')
          : null;

        // Pick a rich multi-node connected derived belief by default instead of a 2-node leaf!
        let focus = focusId ?? deepLink ?? null;
        if (!focus && !search && statusFilter === 'ALL' && offset === 0) {
          const derivedInPage = page.nodes.find((n) => n.type === 'belief' && n.full_id.startsWith('derived:'));
          if (derivedInPage) {
            focus = derivedInPage.id;
          } else {
            const dProbe = await fetchDependencyInventory(
              new URLSearchParams({ q: 'derived:', offset: '0', limit: '4' }),
              controller.signal,
            ).catch(() => null);
            focus = dProbe?.nodes.find((n) => n.type === 'belief')?.id ?? page.nodes[0]?.id ?? null;
          }
        } else if (!focus) {
          focus = page.nodes[0]?.id ?? null;
        }

        const lineage = focus
          ? await fetchDependencyLineage(
              new URLSearchParams({
                node_id: focus,
                revision: page.revision,
                depth: String(depth),
                node_limit: '48',
                edge_limit: '96',
              }),
              controller.signal,
            )
          : null;
        if (controller.signal.aborted) return;
        if (sumRes) setSummary(sumRes);
        setInventory(page);
        setGraph(lineage);
        if (page.nodes.length > 0 && focusId) markModuleComplete('evidence-beliefs', 'action');
        if (lineage) {
          setSelectedId((prev) =>
            prev && lineage.nodes.some((n) => n.id === prev) ? prev : (lineage.root_id ?? focus),
          );
        } else {
          setSelectedId(null);
        }
        setAdjacentOffsets({ parents: 0, dependents: 0 });
        setError(null);
      } catch (e: unknown) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e : new Error(String(e)));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 160);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [search, statusFilter, offset, focusId, depth, reloadEpoch]);

  const handleExpandAdjacent = useCallback(
    async (nodeId: string, direction: 'parents' | 'dependents') => {
      if (!graph || expanding) return;
      const nextOff = adjacentOffsets[direction];
      if (nextOff === null) return;
      setExpanding(true);
      try {
        const res = await fetchDependencyAdjacent(
          new URLSearchParams({
            node_id: nodeId,
            direction,
            offset: String(nextOff),
            limit: '16',
            revision: graph.revision,
          }),
        );
        setGraph((prev) => {
          if (!prev) return prev;
          const mergedNodes = new Map<string, DependencyGraphNodeDto>(prev.nodes.map((n) => [n.id, n]));
          for (const n of res.nodes) {
            if (mergedNodes.size >= MAX_INTERACTIVE_NODES && !mergedNodes.has(n.id)) break;
            mergedNodes.set(n.id, n);
          }
          const mergedEdges = new Map<string, DependencyGraphEdgeDto>(
            prev.edges.map((e) => [e.id ?? `${e.source}->${e.target}:${e.type}`, e]),
          );
          for (const e of res.edges) {
            if (mergedNodes.has(e.source) && mergedNodes.has(e.target)) {
              mergedEdges.set(e.id ?? `${e.source}->${e.target}:${e.type}`, e);
            }
          }
          return {
            ...prev,
            nodes: Array.from(mergedNodes.values()),
            edges: Array.from(mergedEdges.values()),
            truncated: prev.truncated || res.next_offset !== null || mergedNodes.size >= MAX_INTERACTIVE_NODES,
          };
        });
        setAdjacentOffsets((prev) => ({ ...prev, [direction]: res.next_offset }));
        setError(null);
      } catch (e: unknown) {
        if (e instanceof ApiError && e.status === 409) {
          setReloadEpoch((n) => n + 1);
          return;
        }
        setError(e instanceof Error ? e : new Error(String(e)));
      } finally {
        setExpanding(false);
      }
    },
    [graph, expanding, adjacentOffsets],
  );

  const positions = useMemo(
    () => (graph ? graphLayout(graph.nodes, graph.edges) : []),
    [graph],
  );
  const nodeMap = useMemo(
    () => new Map<string, DependencyGraphNodeDto>((graph?.nodes ?? []).map((n) => [n.id, n])),
    [graph],
  );

  const canvasBounds = useMemo(() => {
    const maxX = Math.max(...positions.map((p) => p.x), 0) + NODE_W + PADDING * 2;
    const maxY = Math.max(...positions.map((p) => p.y), 0) + NODE_H + PADDING * 2;
    return { maxX: Math.max(maxX, 520), maxY: Math.max(maxY, 320) };
  }, [positions]);

  const fittedForKeyRef = useRef<string | null>(null);
  useEffect(() => {
    const rootKey = graph?.root_id ?? null;
    if (!rootKey || positions.length === 0) return;
    const el = viewportRef.current;
    if (!el) return;
    const applyFit = (force = false) => {
      const vw = el.clientWidth;
      if (vw <= 100) return;
      const key = `${rootKey}@${Math.round(vw / 24)}`;
      if (!force && fittedForKeyRef.current === key) return;
      const ratio = (vw - 20) / canvasBounds.maxX;
      const minZ = vw < 520 ? 0.34 : 0.5;
      const clamped = Math.max(minZ, Math.min(1, Number(ratio.toFixed(2))));
      setZoom(clamped);
      fittedForKeyRef.current = key;
    };
    const raf = window.requestAnimationFrame(() => applyFit(false));
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => applyFit(false)) : null;
    ro?.observe(el);
    return () => {
      window.cancelAnimationFrame(raf);
      ro?.disconnect();
    };
  }, [graph?.root_id, positions.length, canvasBounds.maxX]);

  function fitToViewport() {
    const vw = viewportRef.current?.clientWidth ?? 900;
    const ratio = (vw - 20) / canvasBounds.maxX;
    const minZ = vw < 520 ? 0.34 : 0.4;
    setZoom(Math.max(minZ, Math.min(1.25, Number(ratio.toFixed(2)))));
  }

  function focusLineage(id: string | null) {
    setFocusId(id);
    setSelectedId(id);
    setAdjacentOffsets({ parents: 0, dependents: 0 });
  }

  function resetView() {
    setZoom(1);
    setDepth(1);
    setFocusId(null);
    setSelectedId(null);
    setSearch('');
    setStatusFilter('ALL');
    setOffset(0);
    setReloadEpoch((n) => n + 1);
    if (viewportRef.current) viewportRef.current.scrollTo({ left: 0, top: 0 });
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Loading knowledge lineage…</span>
      </div>
    );
  }
  if (!inventory && error) return <ErrorBanner error={error} onRetry={() => setReloadEpoch((n) => n + 1)} />;
  if (inventory?.total === 0 && !search && statusFilter === 'ALL') {
    return (
      <EmptyState
        heading="No knowledge lineage populated"
        body="Index a repository on Overview or register a derived rule to explore evidence-to-belief dependencies."
      />
    );
  }

  const posMap = new Map<string, NodePosition>(positions.map((p) => [p.id, p]));
  const nodeCentre = (id: string): [number, number] => {
    const p = posMap.get(id);
    if (!p) return [0, 0];
    const node = nodeMap.get(id);
    if (node?.type !== 'belief') {
      return [p.x + PADDING + EV_W / 2, p.y + PADDING + EV_H / 2];
    }
    return [p.x + PADDING + NODE_W / 2, p.y + PADDING + NODE_H / 2];
  };

  const activeRoot = selectedId ?? graph?.root_id ?? null;
  const lineageRoot = graph?.root_id ?? focusId;
  const evColors = darkTheme
    ? { fill: '#0c2d48', stroke: '#38bdf8', text: '#e0f2fe' }
    : { fill: '#e0f2fe', stroke: '#0284c7', text: '#0c4a6e' };

  return (
    <div className="space-y-4">
      {error && (
        <ErrorBanner
          error={error}
          onRetry={() => {
            setError(null);
            setReloadEpoch((n) => n + 1);
          }}
        />
      )}

      {/* Single Calm Summary + Legend + Controls Strip */}
      <div className="ri-surface p-3.5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-slate-600 dark:text-slate-300">
            {summary && (
              <>
                <span className="font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                  Snapshot #{summary.snapshot_sequence ?? '—'}
                </span>
                <span className="tabular-nums">
                  {summary.belief_count.toLocaleString()} beliefs · {summary.evidence_count.toLocaleString()} evidence · {summary.edge_count.toLocaleString()} links
                </span>
                {summary.derived_pending && <StatusBadge status="PENDING" />}
              </>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[11.5px] font-medium text-slate-600 dark:text-slate-300" aria-label="Node legend">
            <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-2.5 w-2.5 rounded-sm bg-emerald-500" /> Current</span>
            <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-2.5 w-2.5 rounded-sm bg-amber-500" /> Stale / Pending</span>
            <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-2.5 w-2.5 rounded-sm bg-red-500" /> Invalidated</span>
            <span className="inline-flex items-center gap-1.5"><span aria-hidden className="h-3 w-3 bg-sky-500" style={{ clipPath: 'polygon(25% 0,75% 0,100% 50%,75% 100%,25% 100%,0 50%)' }} /> Evidence</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-slate-900/[0.06] pt-2.5 dark:border-slate-100/[0.07]">
          <div className="flex flex-wrap items-center gap-2">
            <input
              id="kn-search"
              name="kn_search"
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
                setFocusId(null);
                setSelectedId(null);
              }}
              placeholder="Search belief, symbol, or file…"
              aria-label="Filter dependency nodes"
              className="w-56 rounded-lg bg-[var(--color-surface-subtle)] px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] dark:text-slate-100"
            />
            <select
              id="kn-status"
              name="kn_status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
                setFocusId(null);
                setSelectedId(null);
              }}
              aria-label="Filter node type or status"
              className="rounded-lg bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-xs text-slate-800 focus:outline-none dark:text-slate-100"
            >
              <option value="ALL">All types</option>
              <option value="CURRENT">Current beliefs</option>
              <option value="STALE">Stale / Pending</option>
              <option value="INVALIDATED">Invalidated</option>
              <option value="EVIDENCE">Evidence facts</option>
            </select>
            <button
              type="button"
              disabled={depth >= 4}
              onClick={() => setDepth(depth + 1)}
              className="ri-btn-secondary !py-1 !px-2.5 !text-xs"
            >
              Expand hops ({depth})
            </button>
            {activeRoot && (
              <>
                <button
                  type="button"
                  disabled={expanding || adjacentOffsets.parents === null || (graph?.nodes.length ?? 0) >= MAX_INTERACTIVE_NODES}
                  onClick={() => { void handleExpandAdjacent(activeRoot, 'parents'); }}
                  className="ri-btn-ghost !py-1 !px-2 !text-xs text-[var(--color-accent-text)] disabled:opacity-40"
                >
                  {adjacentOffsets.parents === null ? 'All parents shown' : '+ Parents'}
                </button>
                <button
                  type="button"
                  disabled={expanding || adjacentOffsets.dependents === null || (graph?.nodes.length ?? 0) >= MAX_INTERACTIVE_NODES}
                  onClick={() => { void handleExpandAdjacent(activeRoot, 'dependents'); }}
                  className="ri-btn-ghost !py-1 !px-2 !text-xs text-[var(--color-accent-text)] disabled:opacity-40"
                >
                  {adjacentOffsets.dependents === null ? 'All dependents shown' : '+ Dependents'}
                </button>
              </>
            )}
          </div>

          <div className="flex items-center gap-1 text-xs">
            <span className="mr-1.5 tabular-nums text-[11px] text-slate-500 dark:text-slate-400">
              {graph?.nodes.length ?? 0} shown
            </span>
            <button type="button" onClick={() => setZoom((z) => Math.max(0.35, Number((z - 0.15).toFixed(2))))} className="ri-btn-ghost !py-1 !px-2" aria-label="Zoom out">−</button>
            <span className="w-10 text-center tabular-nums text-[11px] text-slate-600 dark:text-slate-300">{Math.round(zoom * 100)}%</span>
            <button type="button" onClick={() => setZoom((z) => Math.min(2, Number((z + 0.15).toFixed(2))))} className="ri-btn-ghost !py-1 !px-2" aria-label="Zoom in">+</button>
            <button type="button" onClick={fitToViewport} className="ri-btn-ghost !py-1 !px-2 !text-xs">Fit</button>
            <button type="button" onClick={resetView} className="ri-btn-ghost !py-1 !px-2 !text-xs">Reset</button>
          </div>
        </div>
      </div>

      {/* Main Split View: Pan-Capable Bounded SVG + Humanized Inspector */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1fr_360px]">
        <div
          ref={viewportRef}
          onMouseDown={(e) => {
            if (e.button !== 0 || (e.target as HTMLElement).closest('g[role="button"]')) return;
            if (!viewportRef.current) return;
            dragRef.current = {
              active: true,
              startX: e.clientX,
              startY: e.clientY,
              scrollL: viewportRef.current.scrollLeft,
              scrollT: viewportRef.current.scrollTop,
            };
          }}
          onMouseMove={(e) => {
            if (!dragRef.current.active || !viewportRef.current) return;
            viewportRef.current.scrollLeft = dragRef.current.scrollL - (e.clientX - dragRef.current.startX);
            viewportRef.current.scrollTop = dragRef.current.scrollT - (e.clientY - dragRef.current.startY);
          }}
          onMouseUp={() => { dragRef.current.active = false; }}
          onMouseLeave={() => { dragRef.current.active = false; }}
          title="Drag background to pan; click a node to inspect support and provenance"
          className="ri-surface h-[560px] cursor-grab overflow-auto p-2 active:cursor-grabbing"
        >
          <svg
            width={Math.round(canvasBounds.maxX * zoom)}
            height={Math.round(canvasBounds.maxY * zoom)}
            viewBox={`0 0 ${canvasBounds.maxX} ${canvasBounds.maxY}`}
            className="mx-auto block"
          >
            <defs>
              <marker id="ri-arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
                <path d="M0,0 L0,7 L8,3.5 z" fill={darkTheme ? '#64748b' : '#94a3b8'} />
              </marker>
              <marker id="ri-arrow-sup" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
                <path d="M0,0 L0,7 L8,3.5 z" fill={darkTheme ? '#38bdf8' : '#0284c7'} />
              </marker>
            </defs>

            {(graph?.edges ?? []).map((edge: DependencyGraphEdgeDto, i) => {
              const [x1, y1] = nodeCentre(edge.source);
              const [x2, y2] = nodeCentre(edge.target);
              const isSupports = edge.type === 'supports';
              return (
                <path
                  key={edge.id ?? `${edge.source}-${edge.target}-${i}`}
                  d={`M${x1},${y1} L${x2},${y2}`}
                  stroke={isSupports ? (darkTheme ? '#38bdf8' : '#0284c7') : (darkTheme ? '#64748b' : '#94a3b8')}
                  strokeWidth={1.5}
                  strokeOpacity={0.75}
                  strokeDasharray={isSupports ? '5,3' : undefined}
                  fill="none"
                  markerEnd={isSupports ? 'url(#ri-arrow-sup)' : 'url(#ri-arrow)'}
                />
              );
            })}

            {positions.map((pos) => {
              const node = nodeMap.get(pos.id);
              const isSelected = pos.id === activeRoot;
              const px = pos.x + PADDING;
              const py = pos.y + PADDING;
              const isBelief = !node || node.type === 'belief';
              const displayLabel = node ? formatNodeDisplayLabel(node) : pos.id;
              const visibleLabel = truncate(displayLabel, isBelief ? 24 : 23);
              const pal = beliefPalette(node?.status, darkTheme);
              const tooltip = node
                ? `${displayLabel}${node.file ? ` (${decodeReadableText(node.file)}${node.source_location ? `:${node.source_location}` : ''})` : ''}`
                : pos.id;

              return (
                <g
                  key={pos.id}
                  tabIndex={0}
                  role="button"
                  aria-label={`${visibleLabel} ${node?.type ?? 'node'} ${node?.status ?? ''}`.trim()}
                  onClick={() => {
                    setSelectedId(pos.id);
                    setAdjacentOffsets({ parents: 0, dependents: 0 });
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setSelectedId(pos.id);
                      setAdjacentOffsets({ parents: 0, dependents: 0 });
                    }
                  }}
                  className="cursor-pointer"
                >
                  <title>{tooltip}</title>
                  {isBelief ? (
                    <rect
                      x={px}
                      y={py}
                      width={NODE_W}
                      height={NODE_H}
                      rx={10}
                      fill={pal.fill}
                      stroke={isSelected ? (darkTheme ? '#60a5fa' : '#1d4ed8') : pal.stroke}
                      strokeWidth={isSelected ? 2.5 : 1.3}
                      strokeDasharray={node?.pending_revalidation ? '4,2' : undefined}
                    />
                  ) : (
                    <polygon
                      points={`${px + EV_POINT},${py} ${px + EV_W - EV_POINT},${py} ${px + EV_W},${py + EV_H / 2} ${px + EV_W - EV_POINT},${py + EV_H} ${px + EV_POINT},${py + EV_H} ${px},${py + EV_H / 2}`}
                      fill={evColors.fill}
                      stroke={isSelected ? (darkTheme ? '#7dd3fc' : '#1d4ed8') : evColors.stroke}
                      strokeWidth={isSelected ? 2.5 : 1.25}
                    />
                  )}
                  <text
                    x={px + (isBelief ? NODE_W / 2 : EV_W / 2)}
                    y={py + (isBelief ? NODE_H / 2 : EV_H / 2)}
                    textAnchor="middle"
                    dominantBaseline="middle"
                    fontSize={11.5}
                    fill={isBelief ? pal.text : evColors.text}
                    className="pointer-events-none select-none font-medium"
                  >
                    {visibleLabel}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        <div className="ri-surface h-[560px] overflow-y-auto">
          <NodeDetailSidebar
            selectedNodeId={activeRoot}
            nodeMap={nodeMap}
            onSelectNode={(id) => {
              if (nodeMap.has(id)) {
                setSelectedId(id);
                setAdjacentOffsets({ parents: 0, dependents: 0 });
              } else {
                focusLineage(id);
              }
            }}
            onFocusLineage={focusLineage}
            onExpandAdjacent={handleExpandAdjacent}
          />
        </div>
      </div>

      {/* Paginated Inventory Table with Pagination Anchored in Footer */}
      {inventory && inventory.nodes.length > 0 && (
        <section className="ri-surface overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-900/[0.06] px-4 py-3 dark:border-slate-100/[0.07]">
            <h2 className="text-xs font-semibold tracking-wide text-slate-700 dark:text-slate-200">
              Browse Beliefs &amp; Evidence
            </h2>
            <span className="tabular-nums text-xs text-slate-500 dark:text-slate-400">
              {offset + 1}–{offset + inventory.nodes.length} of {inventory.total.toLocaleString()}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-900/[0.05] text-xs dark:divide-slate-100/[0.06]">
              <thead className="bg-[var(--color-surface-subtle)]">
                <tr>
                  <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Item</th>
                  <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Status</th>
                  <th className="px-4 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Source / Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-900/[0.04] dark:divide-slate-100/[0.05]">
                {inventory.nodes.map((item) => {
                  const display = formatNodeDisplayLabel(item).replace(/^dependency:/, '');
                  const isFocused = item.id === lineageRoot || item.id === activeRoot;
                  return (
                    <tr
                      key={item.id}
                      onClick={() => focusLineage(item.id)}
                      className={
                        isFocused
                          ? 'cursor-pointer bg-[var(--color-accent-soft)]'
                          : 'cursor-pointer hover:bg-[var(--color-surface-subtle)]'
                      }
                    >
                      <td className="px-4 py-2.5 font-medium text-slate-900 dark:text-slate-100">
                        {(() => {
                          const raw = formatNodeDisplayLabel(item).replace(/^dependency:/, '');
                          return raw.includes(':') && !raw.startsWith('exists:')
                            ? raw.replace(/:exists$/, '').replace(/_/g, ' ')
                            : raw;
                        })()}
                      </td>
                      <td className="px-4 py-2.5">
                        <StatusBadge status={item.pending_revalidation ? 'PENDING' : (item.status ?? item.kind ?? item.type)} />
                      </td>
                      <td className="px-4 py-2.5 text-slate-600 dark:text-slate-300">
                        {item.file
                          ? `${decodeReadableText(item.file)}${item.source_location ? `:${item.source_location}` : ''}`
                          : humanizeBeliefText(item.description, item.full_id).replace(/^dependency:/, '')}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-900/[0.06] px-4 py-2.5 text-xs dark:border-slate-100/[0.07]">
            <Link href="/research" prefetch={false} className="font-medium text-[var(--color-accent-text)] hover:underline">
              Inspect belief accounting in Research Lab →
            </Link>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!offset}
                onClick={() => {
                  setOffset(Math.max(0, offset - 24));
                  focusLineage(null);
                }}
                className="ri-btn-secondary !py-1 !px-3 !text-xs"
              >
                Previous 24
              </button>
              <button
                type="button"
                disabled={inventory.next_offset == null}
                onClick={() => {
                  setOffset(inventory.next_offset ?? 0);
                  focusLineage(null);
                }}
                className="ri-btn-secondary !py-1 !px-3 !text-xs"
              >
                Next 24
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}

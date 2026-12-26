'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { ApiError, fetchProjectCallflow } from '@/lib/api/client';
import { readBrowserProjectId, subscribeProjectChange } from '@/lib/api/projectScope';
import type { CallflowSectionDto, GraphifyOperation, NativeCallflowDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { parseSourceLineNumber } from '@/lib/utils/identifiers';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';

interface Props {
  onInspectSymbol: (op: GraphifyOperation, name: string) => void;
}

const KIND_STYLES: Record<string, string> = {
  entry: 'bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200',
  api: 'bg-red-100 text-red-800 dark:bg-red-950/60 dark:text-red-200',
  async: 'bg-purple-100 text-purple-800 dark:bg-purple-950/60 dark:text-purple-200',
  klass: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200',
  ui: 'bg-pink-100 text-pink-800 dark:bg-pink-950/60 dark:text-pink-200',
  module: 'bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-200',
  test: 'bg-zinc-200 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-200',
  concept: 'bg-stone-200 text-stone-800 dark:bg-stone-800 dark:text-stone-200',
  function: 'bg-blue-100 text-blue-800 dark:bg-blue-950/60 dark:text-blue-200',
};

function layoutFlowDiagram(section: CallflowSectionDto) {
  const nodes = section.diagram_nodes;
  const cols = Math.max(1, Math.min(3, Math.ceil(Math.sqrt(Math.max(1, nodes.length)))));
  const w = 216;
  const h = 52;
  const gapX = 112;
  const gapY = 62;
  const pos = new Map<string, { x: number; y: number }>();
  nodes.forEach((n, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    pos.set(n.id, { x: 28 + col * (w + gapX), y: 28 + row * (h + gapY) });
  });
  const totalRows = Math.max(1, Math.ceil(nodes.length / cols));
  const width = Math.max(600, 28 * 2 + cols * w + (cols - 1) * gapX);
  const height = Math.max(196, 28 * 2 + totalRows * h + (totalRows - 1) * gapY);
  return { pos, width, height, nodeW: w, nodeH: h };
}

function edgePortPoints(
  from: { x: number; y: number },
  to: { x: number; y: number },
  w: number,
  h: number,
) {
  const cx1 = from.x + w / 2;
  const cy1 = from.y + h / 2;
  const cx2 = to.x + w / 2;
  const cy2 = to.y + h / 2;
  const dx = cx2 - cx1;
  const dy = cy2 - cy1;
  if (dx === 0 && dy === 0) return { x1: cx1, y1: cy1, x2: cx2, y2: cy2 };
  const s1 = Math.min(dx !== 0 ? (w / 2) / Math.abs(dx) : Infinity, dy !== 0 ? (h / 2) / Math.abs(dy) : Infinity);
  const s2 = Math.min(dx !== 0 ? (w / 2) / Math.abs(dx) : Infinity, dy !== 0 ? (h / 2) / Math.abs(dy) : Infinity);
  return {
    x1: cx1 + dx * s1,
    y1: cy1 + dy * s1,
    x2: cx2 - dx * (s2 + 0.02),
    y2: cy2 - dy * (s2 + 0.02),
  };
}

export default function CallflowExplorerPanel({ onInspectSymbol }: Props) {
  const { openSource } = useSourceDrawer();
  const [projectId, setProjectId] = useState<string | undefined>(() => readBrowserProjectId());
  const [loaded, setLoaded] = useState<{ projectId: string; data: NativeCallflowDto } | null>(null);
  const [errorState, setErrorState] = useState<{ projectId: string; error: Error | ApiError } | null>(null);
  const [selectedId, setSelectedId] = useState<string>('');

  useEffect(() => {
    const sync = () => setProjectId(readBrowserProjectId());
    return subscribeProjectChange(sync);
  }, []);

  useEffect(() => {
    if (!projectId) return;
    const ctrl = new AbortController();
    fetchProjectCallflow(projectId, 12, ctrl.signal)
      .then((res) => {
        setLoaded({ projectId, data: res });
        setSelectedId((prev) => (res.sections.some((s) => s.id === prev) ? prev : res.sections[0]?.id ?? ''));
        setErrorState(null);
      })
      .catch((e: unknown) => {
        if ((e as { name?: string })?.name === 'AbortError') return;
        setErrorState({ projectId, error: e instanceof Error ? e : new Error(String(e)) });
      });
    return () => ctrl.abort();
  }, [projectId]);

  const data = projectId && loaded?.projectId === projectId ? loaded.data : null;
  const error = projectId && errorState?.projectId === projectId ? errorState.error : null;
  const loading = Boolean(projectId) && data === null && error === null;

  const activeSection = useMemo(() => {
    if (!data || data.sections.length === 0) return null;
    return data.sections.find((s) => s.id === selectedId) ?? data.sections[0] ?? null;
  }, [data, selectedId]);

  if (!projectId) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        Select an indexed project in the top bar to view architecture layers &amp; call-flow diagrams.
      </div>
    );
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Deriving call-flow layers…</span>
      </div>
    );
  }

  if (error) {
    return <ErrorBanner error={error} />;
  }

  if (!data || data.sections.length === 0 || !activeSection) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        No clustered architectural call-flow sections were found in this snapshot yet.
      </div>
    );
  }

  const diagram = layoutFlowDiagram(activeSection);

  return (
    <div className="space-y-5">
      {/* Architecture Overview & Inter-Layer Flow Chain */}
      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-2.5 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Architecture Layers ({data.sections.length} layers · {data.community_count} communities)
            </h3>
            <span className="text-xs text-slate-500 dark:text-slate-400">
              Offline view
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            {data.sections.map((sec) => {
              const active = sec.id === activeSection.id;
              return (
                <button
                  key={sec.id}
                  type="button"
                  onClick={() => setSelectedId(sec.id)}
                  className={[
                    'rounded-md border px-2.5 py-1.5 text-left text-xs transition-colors',
                    active
                      ? 'border-blue-600 bg-blue-50 font-semibold text-blue-800 dark:border-blue-400 dark:bg-blue-950/60 dark:text-blue-200'
                      : 'border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700',
                  ].join(' ')}
                >
                  <div>{sec.name}</div>
                  <div className="font-mono text-[10px] opacity-75">
                    {sec.node_count} nodes · {sec.edge_count} intra edges
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-2.5 dark:border-slate-800 dark:bg-slate-900">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Core Inter-Layer Flow Chain</h3>
          <div className="rounded border border-blue-200 bg-blue-50/70 px-3 py-2 font-mono text-xs text-blue-900 dark:border-blue-900 dark:bg-blue-950/30 dark:text-blue-200">
            {data.flow_chain}
          </div>
          {data.overview_edges.length > 0 ? (
            <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-300">
              {data.overview_edges.slice(0, 6).map((oe) => (
                <li key={`${oe.source_section}-${oe.target_section}`} className="font-mono">
                  {oe.source_section} —{oe.top_relation} (×{oe.count})→ {oe.target_section}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              All representative symbols cluster cleanly inside a single architectural layer.
            </p>
          )}
        </section>
      </div>

      {/* Selected Layer Offline Flow Diagram & Key Files */}
      <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              {activeSection.name} — Representative Call Flow
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Keywords: {activeSection.keywords.join(', ') || 'structural nodes'} · {activeSection.diagram_nodes.length} diagram nodes · {activeSection.diagram_edges.length} directed edges
            </p>
          </div>
          {activeSection.key_files.length > 0 && (
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {activeSection.key_files.slice(0, 4).map((kf) => (
                <span key={kf.path} className="rounded bg-slate-100 px-2 py-0.5 font-mono text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  {kf.path} ({kf.nodes})
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="overflow-x-auto rounded-lg bg-[var(--color-surface-subtle)] p-4">
          <svg
            width={diagram.width}
            height={diagram.height}
            viewBox={`0 0 ${diagram.width} ${diagram.height}`}
            className="mx-auto block max-w-full h-auto"
            role="img"
            aria-label={`${activeSection.name} flow diagram`}
          >
            <defs>
              <marker id="cf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 1 L 10 5 L 0 9 z" className="fill-blue-500 dark:fill-sky-400" />
              </marker>
            </defs>
            {activeSection.diagram_edges.map((edge, idx) => {
              const from = diagram.pos.get(edge.source);
              const to = diagram.pos.get(edge.target);
              if (!from || !to) return null;
              const { x1, y1, x2, y2 } = edgePortPoints(from, to, diagram.nodeW, diagram.nodeH);
              return (
                  <line key={idx}
                    x1={x1}
                    y1={y1}
                    x2={x2}
                    y2={y2}
                    className="stroke-blue-400/80 dark:stroke-sky-400/75"
                    strokeWidth={1.6}
                    markerEnd="url(#cf-arrow)"
                  />
              );
            })}
            {activeSection.diagram_edges.map((edge, idx) => {
              const from = diagram.pos.get(edge.source);
              const to = diagram.pos.get(edge.target);
              if (!from || !to) return null;
              const { x1, y1, x2, y2 } = edgePortPoints(from, to, diagram.nodeW, diagram.nodeH);
              const mx = (x1 + x2) / 2;
              const my = (y1 + y2) / 2;
              const relText = edge.relation.replace(/_/g, ' ');
              const pillW = Math.max(44, relText.length * 6.5 + 14);
              return (
                <g key={`${edge.source}-${edge.target}-${idx}`}>
                  <rect
                    x={mx - pillW / 2}
                    y={my - 9}
                    width={pillW}
                    height={18}
                    rx={9}
                    className="fill-white/95 stroke-slate-200 dark:fill-slate-900/95 dark:stroke-slate-700"
                    strokeWidth={1}
                  />
                  <text
                    x={mx}
                    y={my + 3}
                    textAnchor="middle"
                    className="fill-slate-700 dark:fill-slate-200"
                    fontSize={9.5}
                    fontFamily="ui-monospace, monospace"
                  >
                    {relText}
                  </text>
                </g>
              );
            })}
            {activeSection.diagram_nodes.map((node) => {
              const p = diagram.pos.get(node.id);
              if (!p) return null;
              return (
                <g
                  key={node.id}
                  onClick={() => onInspectSymbol('callers', node.label.replace(/\(\)$/, ''))}
                  className="cursor-pointer"
                >
                  <title>{`${node.label}${node.source_file ? ` (${node.source_file})` : ''}`}</title>
                  <rect
                    x={p.x}
                    y={p.y}
                    width={diagram.nodeW}
                    height={diagram.nodeH}
                    rx={8}
                    className="fill-white stroke-slate-300 hover:stroke-blue-500 dark:fill-slate-900 dark:stroke-slate-700 dark:hover:stroke-sky-400"
                    strokeWidth={1.5}
                  />
                  <text
                    x={p.x + 12}
                    y={p.y + 21}
                    className="fill-slate-900 dark:fill-slate-100 font-semibold"
                    fontSize={11}
                    fontFamily="ui-monospace, monospace"
                  >
                    {node.label.length > 26 ? `${node.label.slice(0, 25)}…` : node.label}
                  </text>
                  <text
                    x={p.x + 12}
                    y={p.y + 38}
                    className="fill-slate-600 dark:fill-slate-300"
                    fontSize={9.5}
                    fontFamily="ui-monospace, monospace"
                  >
                    {(() => {
                      const sub = node.source_file || (node.kind === 'klass' ? 'class' : node.kind);
                      return sub.length > 29 ? `${sub.slice(0, 28)}…` : sub;
                    })()}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        {/* Native Graphify Call Table (Whole-graph callers & callees preserved) */}
        <div className="overflow-x-auto rounded border border-slate-200 dark:border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-500 dark:bg-slate-950 dark:text-slate-400">
              <tr>
                <th className="px-3 py-2">Node</th>
                <th className="px-3 py-2">Kind</th>
                <th className="px-3 py-2">Callers / Inbound</th>
                <th className="px-3 py-2">Callees / Outbound</th>
                <th className="px-3 py-2">Inspect</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {activeSection.call_rows.map((row) => (
                <tr key={row.node_id} className="bg-white dark:bg-slate-900">
                  <td className="px-3 py-2">
                    <div className="font-mono font-medium text-slate-900 dark:text-slate-100">{row.label}</div>
                    {row.source_file && (
                      <button
                        type="button"
                        onClick={() => openSource(row.source_file!, parseSourceLineNumber(row.source_location))}
                        className="font-mono text-[11px] text-slate-500 hover:text-[var(--color-accent-text)] hover:underline dark:text-slate-400"
                      >
                        {row.source_file}{row.source_location ? `:${row.source_location}` : ''}
                      </button>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <span className={`inline-block rounded px-1.5 py-0.5 text-xs font-medium ${KIND_STYLES[row.kind] ?? KIND_STYLES.function}`}>
                      {row.kind === 'klass' ? 'class' : row.kind}
                    </span>
                  </td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-700 dark:text-slate-300">
                    {row.callers.length > 0 ? row.callers.join(', ') : <span className="text-slate-400">External entry / no inbound</span>}
                  </td>
                  <td className="px-3 py-2 font-mono text-[11px] text-slate-700 dark:text-slate-300">
                    {row.callees.length > 0 ? row.callees.join(', ') : <span className="text-slate-400">No direct outbound</span>}
                  </td>
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => onInspectSymbol('affected', row.label.replace(/\(\)$/, ''))}
                      className="rounded border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:border-blue-400 hover:text-blue-700 dark:border-slate-700 dark:text-slate-300"
                    >
                      Impact
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <details className="rounded border border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-slate-950">
          <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-slate-700 dark:text-slate-300">
            Call-Flow Mermaid Diagram Source (.mmd)
          </summary>
          <pre tabIndex={0} aria-label="Mermaid diagram source" className="overflow-x-auto border-t border-slate-200 p-3 font-mono text-xs text-slate-700 dark:border-slate-800 dark:text-slate-300">
            {activeSection.mermaid}
          </pre>
        </details>
      </section>
    </div>
  );
}

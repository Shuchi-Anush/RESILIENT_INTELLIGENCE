'use client';

import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { FileCode2, Search } from 'lucide-react';
import { fetchGraphifyArchitecture, fetchPresentationText } from '@/lib/api/client';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import type {
  ArchitectureCommunityDto,
  CodeGraphDirectedEdgeDto,
  CodeGraphQueryNodeDto,
  GraphifyOperation,
} from '@/lib/api/types';
import {
  normalizeGraphifyEdgeDirection,
  parseSourceLineNumber,
  type RawGraphEdgeRecord,
} from '@/lib/utils/identifiers';

interface RawGraphJson {
  nodes?: Array<{
    id?: string;
    label?: string;
    source_file?: string;
    source_location?: string;
    file_type?: string;
    community?: number;
  }>;
  links?: RawGraphEdgeRecord[];
  edges?: RawGraphEdgeRecord[];
}

interface Props {
  refreshEpoch: number;
  canvasSelectedLabel?: string | null;
  onFocusNodeInCanvas?: (label: string) => void;
  onRunQuery: (op: GraphifyOperation, symbol: string) => void;
}

export default function CanvasInspectorSidebar({
  refreshEpoch,
  canvasSelectedLabel,
  onFocusNodeInCanvas,
  onRunQuery,
}: Props) {
  const { openSource } = useSourceDrawer();
  const [nodes, setNodes] = useState<CodeGraphQueryNodeDto[]>([]);
  const [edges, setEdges] = useState<CodeGraphDirectedEdgeDto[]>([]);
  const [commMeta, setCommMeta] = useState<Map<number, ArchitectureCommunityDto>>(new Map());
  const [search, setSearch] = useState('');
  const [communityFilter, setCommunityFilter] = useState<string>('all');
  const [relationFilter, setRelationFilter] = useState<string>('all');
  const [manualSelect, setManualSelect] = useState<{ labelKey: string | null; id: string } | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);

  const canvasMatchedId = useMemo(() => {
    if (!canvasSelectedLabel) return null;
    const match = nodes.find((n) => n.label === canvasSelectedLabel)
      ?? nodes.find((n) => n.label.startsWith(canvasSelectedLabel));
    return match?.id ?? null;
  }, [canvasSelectedLabel, nodes]);
  const activeCanvasKey = canvasSelectedLabel ?? null;
  const selectedId =
    manualSelect && manualSelect.labelKey === activeCanvasKey
      ? manualSelect.id
      : canvasMatchedId;

  useEffect(() => {
    let active = true;
    Promise.all([
      fetchPresentationText('graph.json', { bypassCache: true }),
      fetchGraphifyArchitecture(null, { bypassCache: true }).catch(() => null),
    ])
      .then(([text, arch]) => {
        if (!active) return;
        const parsed = JSON.parse(text) as RawGraphJson;
        const rawEdges = (parsed.links ?? parsed.edges ?? []).map(normalizeGraphifyEdgeDirection);
        const degMap = new Map<string, number>();
        for (const e of rawEdges) {
          degMap.set(e.source, (degMap.get(e.source) ?? 0) + 1);
          degMap.set(e.target, (degMap.get(e.target) ?? 0) + 1);
        }
        const loadedNodes: CodeGraphQueryNodeDto[] = (parsed.nodes ?? []).map((n) => {
          const id = String(n.id ?? '');
          return {
            id,
            label: String(n.label ?? id),
            source_file: String(n.source_file ?? ''),
            source_location: typeof n.source_location === 'string' ? n.source_location : undefined,
            file_type: String(n.file_type ?? ''),
            community: typeof n.community === 'number' ? n.community : null,
            degree: degMap.get(id) ?? 0,
          };
        });
        setNodes(loadedNodes);
        setEdges(rawEdges);
        const cmap = new Map<number, ArchitectureCommunityDto>();
        for (const c of arch?.communities ?? []) cmap.set(c.id, c);
        setCommMeta(cmap);
        setLoadErr(null);
      })
      .catch((e: unknown) => {
        if (active) setLoadErr(e instanceof Error ? e.message : String(e));
      });
    return () => { active = false; };
  }, [refreshEpoch]);

  const nodeById = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);

  const communities = useMemo(() => {
    return Array.from(
      new Set(nodes.map((n) => n.community).filter((c): c is number => c !== null)),
    ).sort((a, b) => a - b);
  }, [nodes]);

  const relations = useMemo(() => {
    return Array.from(new Set(edges.map((e) => e.relation).filter(Boolean))).sort();
  }, [edges]);

  const nodesWithRelation = useMemo(() => {
    if (relationFilter === 'all') return null;
    const set = new Set<string>();
    for (const e of edges) {
      if (e.relation === relationFilter) {
        set.add(e.source);
        set.add(e.target);
      }
    }
    return set;
  }, [edges, relationFilter]);

  const filteredNodes = useMemo(() => {
    const q = search.trim().toLowerCase();
    return nodes
      .filter((n) => {
        if (communityFilter !== 'all' && String(n.community ?? '') !== communityFilter) return false;
        if (nodesWithRelation && !nodesWithRelation.has(n.id)) return false;
        if (!q) return true;
        return `${n.id} ${n.label} ${n.source_file}`.toLowerCase().includes(q);
      })
      .sort((a, b) => b.degree - a.degree || a.label.localeCompare(b.label));
  }, [nodes, search, communityFilter, nodesWithRelation]);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedId) ?? filteredNodes[0] ?? null,
    [nodes, filteredNodes, selectedId],
  );

  const selectedOutgoing = useMemo(
    () => (selectedNode ? edges.filter((e) => e.source === selectedNode.id && (relationFilter === 'all' || e.relation === relationFilter)) : []),
    [edges, selectedNode, relationFilter],
  );
  const selectedIncoming = useMemo(
    () => (selectedNode ? edges.filter((e) => e.target === selectedNode.id && (relationFilter === 'all' || e.relation === relationFilter)) : []),
    [edges, selectedNode, relationFilter],
  );

  function selectAndFocus(node: CodeGraphQueryNodeDto) {
    setManualSelect({ labelKey: activeCanvasKey, id: node.id });
    onFocusNodeInCanvas?.(node.label);
  }

  function communityName(cid: number): string {
    const c = commMeta.get(cid);
    if (!c) return `Group ${cid}`;
    const lbl = c.label.trim();
    const hub = (c.hub_label ?? '').trim();
    if (hub && hub.toLowerCase() !== lbl.toLowerCase() && hub.replace(/\(\)$/, '').toLowerCase() !== lbl.toLowerCase()) {
      return `${lbl} (${hub})`;
    }
    return lbl;
  }

  const isCallable = Boolean(selectedNode?.label.endsWith('()'));

  return (
    <aside className="ri-surface flex h-[670px] flex-col overflow-hidden">
      <div className="border-b border-slate-900/[0.06] p-3.5 space-y-2.5 dark:border-slate-100/[0.07]">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold tracking-wide text-slate-700 dark:text-slate-200">
            Symbol Inspector
          </h2>
          <span className="tabular-nums text-xs text-slate-500 dark:text-slate-400">
            {filteredNodes.length} of {nodes.length}
          </span>
        </div>
        <label className="flex items-center gap-2 rounded-lg bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-xs focus-within:ring-2 focus-within:ring-[var(--color-focus)]">
          <Search size={13} aria-hidden className="shrink-0 text-slate-400" />
          <input
            id="ci-search"
            name="ci_search"
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Find symbol or file…"
            aria-label="Search symbols or files"
            className="w-full min-w-0 bg-transparent text-slate-900 focus:outline-none dark:text-slate-100"
          />
        </label>
        <div className="grid grid-cols-2 gap-1.5">
          <select
            id="ci-community"
            name="ci_community"
            value={communityFilter}
            onChange={(e) => setCommunityFilter(e.target.value)}
            aria-label="Filter by group"
            className="w-full rounded-md bg-[var(--color-surface-subtle)] px-2 py-1 text-xs text-slate-800 focus:outline-none dark:text-slate-100"
          >
            <option value="all">All groups ({communities.length})</option>
            {communities.map((cid) => (
              <option key={cid} value={String(cid)}>{communityName(cid)}</option>
            ))}
          </select>
          <select
            id="ci-relation"
            name="ci_relation"
            value={relationFilter}
            onChange={(e) => setRelationFilter(e.target.value)}
            aria-label="Filter by relationship"
            className="w-full rounded-md bg-[var(--color-surface-subtle)] px-2 py-1 text-xs text-slate-800 focus:outline-none dark:text-slate-100"
          >
            <option value="all">All relations ({relations.length})</option>
            {relations.map((rel) => (
              <option key={rel} value={rel}>{rel.replace(/_/g, ' ')}</option>
            ))}
          </select>
        </div>
      </div>

      {loadErr && <p className="p-3 text-xs text-red-600 dark:text-red-400">{loadErr}</p>}

      <div className="h-40 overflow-y-auto border-b border-slate-900/[0.06] divide-y divide-slate-900/[0.04] dark:border-slate-100/[0.07] dark:divide-slate-100/[0.05]">
        {filteredNodes.slice(0, 120).map((n) => {
          const active = selectedNode?.id === n.id;
          return (
            <button
              key={n.id}
              type="button"
              onClick={() => selectAndFocus(n)}
              className={[
                'w-full px-3.5 py-1.5 text-left text-xs transition-colors',
                active
                  ? 'bg-[var(--color-accent-soft)] text-[var(--color-accent-text)]'
                  : 'hover:bg-[var(--color-surface-subtle)]',
              ].join(' ')}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate font-mono font-medium">{n.label}</span>
                <span className="shrink-0 tabular-nums text-[11px] text-slate-500 dark:text-slate-400">{n.degree}</span>
              </div>
              {n.source_file && (
                <div className="truncate text-[11px] text-slate-500 dark:text-slate-400">{n.source_file}</div>
              )}
            </button>
          );
        })}
      </div>

      <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5 text-xs">
        {selectedNode ? (
          <>
            <div className="space-y-1">
              <div className="font-mono text-sm font-semibold text-slate-900 dark:text-slate-100">
                {selectedNode.label}
              </div>
              <div className="text-slate-500 dark:text-slate-400">
                {selectedNode.source_file || 'External / concept'}
                {selectedNode.community !== null ? ` · ${commMeta.get(selectedNode.community)?.label ?? `Group ${selectedNode.community}`}` : ''}
              </div>
            </div>

            <div className="flex flex-wrap gap-1">
              {selectedNode.source_file && (
                <button
                  type="button"
                  onClick={() => openSource(selectedNode.source_file, parseSourceLineNumber(selectedNode.source_location))}
                  className="ri-btn-secondary !py-1 !px-2 !text-[11.5px]"
                >
                  <FileCode2 size={12} aria-hidden /> Source
                </button>
              )}
              <button
                type="button"
                onClick={() => onRunQuery('explain', selectedNode.id)}
                className="ri-btn-ghost !py-1 !px-1.5 !text-[11.5px]"
              >
                Explain
              </button>
              <button
                type="button"
                onClick={() => onRunQuery('affected', selectedNode.id)}
                className="ri-btn-ghost !py-1 !px-1.5 !text-[11.5px]"
              >
                Impact
              </button>
              <Link
                href={`/ask?q=${encodeURIComponent(isCallable ? `Which functions call ${selectedNode.label.replace(/\(\)$/, '')}?` : `Where is ${selectedNode.label} defined?`)}`}
                prefetch={false}
                className="ri-btn-ghost !py-1 !px-1.5 !text-[11.5px] text-[var(--color-accent-text)]"
              >
                Ask →
              </Link>
              {selectedNode.source_file && (
                <Link
                  href={`/evidence?source_file=${encodeURIComponent(selectedNode.source_file)}`}
                  prefetch={false}
                  className="ri-btn-ghost !py-1 !px-1.5 !text-[11.5px]"
                >
                  Evidence
                </Link>
              )}
            </div>

            <div className="space-y-1.5">
              <p className="font-semibold text-slate-700 dark:text-slate-200">
                Outgoing ({selectedOutgoing.length})
              </p>
              {selectedOutgoing.length === 0 ? (
                <p className="text-slate-400">No outgoing relationships.</p>
              ) : (
                <ul className="space-y-1">
                  {selectedOutgoing.slice(0, 40).map((e, i) => {
                    const tgt = nodeById.get(e.target);
                    return (
                      <li key={i} className="flex items-center justify-between gap-2 rounded-md bg-[var(--color-surface-subtle)] px-2.5 py-1.5">
                        <button
                          type="button"
                          onClick={() => tgt && selectAndFocus(tgt)}
                          className="min-w-0 truncate text-left font-mono text-[11.5px] text-slate-800 hover:text-[var(--color-accent-text)] hover:underline dark:text-slate-200"
                          title={tgt?.source_file ? `${tgt.label} (${tgt.source_file})` : tgt?.label}
                        >
                          {tgt?.label ?? e.target}
                          {tgt?.label.startsWith('.') && tgt.source_file && (
                            <span className="ml-1 font-sans text-[10px] text-slate-500">({tgt.source_file.split('/').pop()})</span>
                          )}
                        </button>
                        <span className="shrink-0 text-[11px] text-slate-500 dark:text-slate-400">
                          {e.relation.replace(/_/g, ' ')}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            <div className="space-y-1.5">
              <p className="font-semibold text-slate-700 dark:text-slate-200">
                Incoming ({selectedIncoming.length})
              </p>
              {selectedIncoming.length === 0 ? (
                <p className="text-slate-400">No incoming relationships.</p>
              ) : (
                <ul className="space-y-1">
                  {selectedIncoming.slice(0, 40).map((e, i) => {
                    const src = nodeById.get(e.source);
                    return (
                      <li key={i} className="flex items-center justify-between gap-2 rounded-md bg-[var(--color-surface-subtle)] px-2.5 py-1.5">
                        <button
                          type="button"
                          onClick={() => src && selectAndFocus(src)}
                          className="min-w-0 truncate text-left font-mono text-[11.5px] text-slate-800 hover:text-[var(--color-accent-text)] hover:underline dark:text-slate-200"
                          title={src?.source_file ? `${src.label} (${src.source_file})` : src?.label}
                        >
                          {src?.label ?? e.source}
                          {src?.label.startsWith('.') && src.source_file && (
                            <span className="ml-1 font-sans text-[10px] text-slate-500">({src.source_file.split('/').pop()})</span>
                          )}
                        </button>
                        <span className="shrink-0 text-[11px] text-slate-500 dark:text-slate-400">
                          {e.relation.replace(/_/g, ' ')}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </>
        ) : (
          <p className="text-slate-400">Select a symbol to inspect relationships.</p>
        )}
      </div>
    </aside>
  );
}

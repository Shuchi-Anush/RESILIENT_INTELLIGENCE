'use client';

import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, FileCode2, Folder, FolderOpen, Search } from 'lucide-react';
import { ApiError, fetchProjectTree } from '@/lib/api/client';
import { readBrowserProjectId, subscribeProjectChange } from '@/lib/api/projectScope';
import type { GraphifyOperation, NativeTreeDto, TreeNodeDataDto } from '@/lib/api/types';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { parseSourceLineNumber } from '@/lib/utils/identifiers';

interface Props {
  onInspectSymbol: (op: GraphifyOperation, name: string) => void;
}

function collectFolderPaths(node: TreeNodeDataDto, prefix = '', maxDepth = 3, depth = 0): string[] {
  const path = prefix ? `${prefix}/${node.name}` : node.name;
  const out: string[] = [];
  if (node.children.length > 0 && depth < maxDepth) {
    out.push(path);
    for (const child of node.children) {
      out.push(...collectFolderPaths(child, path, maxDepth, depth + 1));
    }
  }
  return out;
}

function filterTree(node: TreeNodeDataDto, needle: string): TreeNodeDataDto | null {
  if (!needle) return node;
  if (node.name.toLowerCase().includes(needle)) return node;
  const filteredChildren = node.children
    .map((child) => filterTree(child, needle))
    .filter((child): child is TreeNodeDataDto => child !== null);
  if (filteredChildren.length === 0) return null;
  return {
    ...node,
    children: filteredChildren,
  };
}

export default function NativeTreePanel({ onInspectSymbol }: Props) {
  const { openSource } = useSourceDrawer();
  const [projectId, setProjectId] = useState<string | undefined>(() => readBrowserProjectId());
  const [loaded, setLoaded] = useState<{ projectId: string; tree: NativeTreeDto } | null>(null);
  const [errorState, setErrorState] = useState<{ projectId: string; error: Error | ApiError } | null>(null);
  const [filter, setFilter] = useState('');
  const [expanded, setExpanded] = useState<Set<string> | null>(null);

  useEffect(() => {
    const sync = () => setProjectId(readBrowserProjectId());
    return subscribeProjectChange(sync);
  }, []);

  useEffect(() => {
    if (!projectId) return;
    const ctrl = new AbortController();
    fetchProjectTree(projectId, ctrl.signal)
      .then((res) => {
        setLoaded({ projectId, tree: res });
        setExpanded(new Set(collectFolderPaths(res.root, '', 2)));
        setErrorState(null);
      })
      .catch((e: unknown) => {
        if ((e as { name?: string })?.name === 'AbortError') return;
        setErrorState({ projectId, error: e instanceof Error ? e : new Error(String(e)) });
      });
    return () => ctrl.abort();
  }, [projectId]);

  const tree = projectId && loaded?.projectId === projectId ? loaded.tree : null;
  const error = projectId && errorState?.projectId === projectId ? errorState.error : null;
  const loading = Boolean(projectId) && tree === null && error === null;
  const activeExpanded = expanded ?? new Set<string>();

  const filteredRoot = useMemo(() => {
    if (!tree) return null;
    return filterTree(tree.root, filter.trim().toLowerCase());
  }, [tree, filter]);

  if (!projectId) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        Select an indexed project in the top bar to browse its module &amp; symbol tree.
      </div>
    );
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Building module tree…</span>
      </div>
    );
  }

  if (error) {
    return <ErrorBanner error={error} />;
  }

  if (!tree || !filteredRoot) {
    return (
      <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2">
          <Search size={14} className="text-slate-400" aria-hidden />
          <input
            type="text"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter folders, files, or symbols…"
            className="w-72 rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
          />
        </div>
        <p className="text-sm text-slate-500 dark:text-slate-400">No tree nodes matched &ldquo;{filter}&rdquo;.</p>
      </div>
    );
  }

  const togglePath = (path: string) => {
    setExpanded((prev) => {
      const next = new Set(prev ?? activeExpanded);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const renderNode = (node: TreeNodeDataDto, prefix: string, depth: number) => {
    const path = prefix ? `${prefix}/${node.name}` : node.name;
    const isBranch = node.children.length > 0;
    const isOpen = filter.trim().length > 0 || activeExpanded.has(path);
    const primaryLoc = node.symbol;
    const selector = primaryLoc && `tree-node:${tree.snapshot.snapshot_hash}:${primaryLoc.id}`;

    const displayName = depth === 0 && node.name === 'c' ? 'Repository root' : node.name;
    return (
      <div key={selector || path} className="select-none">
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded px-2 py-1 text-xs hover:bg-slate-100 dark:hover:bg-slate-800/70"
          style={{ paddingLeft: `${depth * 18 + 8}px` }}
        >
          <div className="flex min-w-0 items-center gap-1.5">
            {isBranch ? (
              <button
                type="button"
                onClick={() => togglePath(path)}
                aria-label={`${isOpen ? 'Collapse' : 'Expand'} ${displayName}`}
                className="inline-flex items-center gap-1 text-left font-medium text-slate-800 dark:text-slate-100"
              >
                {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                {isOpen ? <FolderOpen size={14} className="text-amber-600 dark:text-amber-400" /> : <Folder size={14} className="text-amber-600 dark:text-amber-400" />}
                <span className="truncate font-mono">{displayName}</span>
              </button>
            ) : (
              <div className="flex items-center gap-1.5 pl-4">
                <FileCode2 size={13} className="shrink-0 text-blue-600 dark:text-blue-400" aria-hidden />
                <span className="truncate font-mono text-slate-900 dark:text-slate-100">{node.name}</span>
              </div>
            )}
            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-500 dark:bg-slate-800 dark:text-slate-400">
              {node.total_count}
            </span>
          </div>

          {primaryLoc && selector && (
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <button
                  type="button"
                  onClick={() => openSource(primaryLoc.source_file, parseSourceLineNumber(primaryLoc.source_location))}
                  title="Open source inline"
                  className="font-mono text-slate-500 hover:text-[var(--color-accent-text)] hover:underline dark:text-slate-400"
                >
                  {primaryLoc.source_file}{primaryLoc.source_location ? `:${primaryLoc.source_location}` : ''}
                </button>
              <button
                type="button"
                onClick={() => onInspectSymbol('def', selector)}
                className="rounded border border-slate-200 px-1.5 py-0.5 text-slate-600 hover:border-blue-400 hover:text-blue-700 dark:border-slate-700 dark:text-slate-300 dark:hover:text-blue-300"
              >
                Def
              </button>
              <button
                type="button"
                onClick={() => onInspectSymbol('callers', selector)}
                className="rounded border border-slate-200 px-1.5 py-0.5 text-slate-600 hover:border-blue-400 hover:text-blue-700 dark:border-slate-700 dark:text-slate-300 dark:hover:text-blue-300"
              >
                Callers
              </button>
              <button
                type="button"
                onClick={() => onInspectSymbol('affected', selector)}
                className="rounded border border-slate-200 px-1.5 py-0.5 text-slate-600 hover:border-blue-400 hover:text-blue-700 dark:border-slate-700 dark:text-slate-300 dark:hover:text-blue-300"
              >
                Impact
              </button>
            </div>
          )}
        </div>
        {isBranch && isOpen && node.children.map((child) => renderNode(child, path, depth + 1))}
      </div>
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-slate-800 dark:text-slate-100">
            Module &amp; Symbol Tree
          </span>
          <span className="text-slate-500 dark:text-slate-400">
            Snapshot #{tree.snapshot.snapshot_sequence} · {tree.total_nodes} nodes · Offline view
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="relative flex items-center">
            <Search size={13} className="pointer-events-none absolute left-2.5 text-slate-400" aria-hidden />
            <input
              id="nt-filter"
              name="nt_filter"
              type="text"
              aria-label="Filter module tree"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter path or symbol…"
              className="w-56 rounded border border-slate-300 bg-white py-1 pl-7 pr-2.5 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
            />
          </label>
          <button
            type="button"
            onClick={() => setExpanded(new Set(collectFolderPaths(tree.root, '', 8)))}
            className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            Expand All
          </button>
          <button
            type="button"
            onClick={() => setExpanded(new Set([tree.root.name]))}
            className="rounded border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            Collapse
          </button>
        </div>
      </div>

      <div className="max-h-[680px] overflow-y-auto rounded-lg border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900">
        {renderNode(filteredRoot, '', 0)}
      </div>
    </div>
  );
}

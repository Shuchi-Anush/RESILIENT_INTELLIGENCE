'use client';
import { useOriginFreshness } from '@/lib/api/useOriginFreshness';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Fullscreen, Maximize2, Minimize2, RefreshCw, X } from 'lucide-react';
import {
  ApiError,
  fetchCodeGraphSummary,
  fetchGraphifyCapabilities,
  postGenerateCodeGraph,
} from '@/lib/api/client';
import type {
  CapabilitiesDto,
  CodeGraphSummaryDto,
  GraphifyOperation,
} from '@/lib/api/types';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';
import EmptyState from '@/components/ui/EmptyState';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import StructuralQueryWorkbench from './StructuralQueryWorkbench';
import ArchitectureInsightsPanel from './ArchitectureInsightsPanel';
import CanvasInspectorSidebar from './CanvasInspectorSidebar';
import NativeTreePanel from './NativeTreePanel';
import CallflowExplorerPanel from './CallflowExplorerPanel';

type TabId = 'canvas' | 'tree' | 'callflow' | 'architecture' | 'queries';

interface ExplorerProps {
  initialTab?: TabId;
  initialOp?: GraphifyOperation | null;
  initialName?: string | null;
}

export default function CodeGraphExplorer({
  initialTab = 'canvas',
  initialOp = null,
  initialName = null,
}: ExplorerProps = {}) {
  const [summary, setSummary] = useState<CodeGraphSummaryDto | null>(null);
  useOriginFreshness(summary?.status === 'available', setSummary);
  const [caps, setCaps] = useState<CapabilitiesDto | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [tab, setTab] = useState<TabId>(initialTab);
  const [renderer, setRenderer] = useState<'native-offline' | 'offline' | 'vis'>('native-offline');
  const [refreshEpoch, setRefreshEpoch] = useState(1);
  const [wideCanvas, setWideCanvas] = useState(false);
  const [fullScreen, setFullScreen] = useState(false);
  const [darkTheme, setDarkTheme] = useState(false);
  const [canvasSelectedLabel, setCanvasSelectedLabel] = useState<string | null>(null);
  const [readyEpoch, setReadyEpoch] = useState<number | null>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [prefillOp, setPrefillOp] = useState<GraphifyOperation | null>(initialOp);
  const [prefillName, setPrefillName] = useState<string | null>(initialName);
  const nativeStabilizing = renderer === 'native-offline' && readyEpoch !== refreshEpoch;

  useEffect(() => {
    if (renderer !== 'native-offline') return;
    const timer = window.setTimeout(() => setReadyEpoch(refreshEpoch), 15000);
    return () => window.clearTimeout(timer);
  }, [renderer, refreshEpoch]);

  useEffect(() => {
    const sync = () => {
      const isDark = document.documentElement.classList.contains('dark');
      setDarkTheme(isDark);
      iframeRef.current?.contentWindow?.postMessage(
        { type: 'ri-graph-theme', theme: isDark ? 'dark' : 'light' },
        '*',
      );
    };
    sync();
    window.addEventListener('ri-theme-change', sync);
    const onMessage = (ev: MessageEvent) => {
      if (ev.source !== iframeRef.current?.contentWindow) return;
      if (!ev.data || typeof ev.data !== 'object') return;
      if (ev.data.type === 'ri-graph-ready') {
        setReadyEpoch(refreshEpoch);
        return;
      }
      if (
        ev.data.type === 'ri-graph-select' &&
        typeof ev.data.label === 'string' &&
        ev.data.label.trim().length > 0 &&
        ev.data.label.length <= 512 &&
        !/[\r\n\0]/.test(ev.data.label)
      ) {
        setCanvasSelectedLabel(ev.data.label.trim());
      }
    };
    window.addEventListener('message', onMessage);
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setFullScreen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('ri-theme-change', sync);
      window.removeEventListener('message', onMessage);
      window.removeEventListener('keydown', onKey);
    };
  }, [refreshEpoch]);

  const reloadAll = useCallback(async () => {
    const s = await fetchCodeGraphSummary();
    setSummary(s);
    setError(null);
    fetchGraphifyCapabilities({ bypassCache: true })
      .then((c) => setCaps(c))
      .catch(() => null);
  }, []);

  useEffect(() => {
    let active = true;
    fetchCodeGraphSummary()
      .then((s) => {
        if (active) setSummary(s);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    fetchGraphifyCapabilities({ bypassCache: true })
      .then((c) => {
        if (active) setCaps(c);
      })
      .catch(() => null);
    return () => { active = false; };
  }, []);

  async function handleGenerate() {
    if (generating) return;
    setGenerating(true);
    setError(null);
    try {
      const updated = await postGenerateCodeGraph();
      setSummary(updated);
      setRefreshEpoch((n) => n + 1);
      markModuleComplete('explore-graph', 'action');
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      setGenerating(false);
    }
  }

  function jumpToStructuralQuery(op: GraphifyOperation, symbol: string) {
    setPrefillOp(op);
    setPrefillName(symbol);
    setTab('queries');
    markModuleComplete('explore-graph', 'action');
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Loading Code Graph…</span>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {error && (
        <ErrorBanner
          error={error}
          onRetry={() => {
            setLoading(true);
            void reloadAll().finally(() => setLoading(false));
          }}
        />
      )}

      {summary?.status === 'uninitialized' && (
        <EmptyState
          heading="No repository selected yet"
          body="Select or import a repository on Overview to explore its interactive code graph."
        />
      )}

      {summary?.status === 'not_generated' && (
        <div className="ri-surface p-8 text-center space-y-3">
          <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Code graph not built yet</h2>
          <p className="mx-auto max-w-md text-sm text-slate-600 dark:text-slate-300">
            Generate the interactive offline code graph and architecture summary for this snapshot.
          </p>
          <button type="button" disabled={generating} onClick={() => void handleGenerate()} className="ri-btn-primary">
            <RefreshCw size={14} aria-hidden /> {generating ? 'Building graph…' : 'Build code graph'}
          </button>
        </div>
      )}

      {summary?.status === 'stale' && (
        <div role="status" className="ri-surface-subtle flex flex-wrap items-center justify-between gap-3 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          <span>
            <strong>Source changed since last graph build.</strong> Refresh Changes first so the visualization matches your latest files.
          </span>
          <Link href="/changes" prefetch={false} className="ri-btn-secondary !text-xs">
            Review changes →
          </Link>
        </div>
      )}

      {summary?.status === 'available' && (
        <>
          {/* Single Calm Header Bar: segmented views + essential actions (zero 3-row toolbar soup!) */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div role="tablist" aria-label="Explore views" className="inline-flex flex-wrap items-center gap-0.5 rounded-lg bg-slate-900/[0.045] p-1 dark:bg-white/[0.06]">
              {(
                [
                  ['canvas', 'Graph'],
                  ['tree', 'File Tree'],
                  ['callflow', 'Call Flow'],
                  ['architecture', 'Architecture'],
                  ['queries', `Queries (${caps?.operations.length ?? 14})`],
                ] as Array<[TabId, string]>
              ).map(([id, label]) => {
                const active = tab === id;
                return (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setTab(id)}
                    className={
                      active
                        ? 'rounded-md bg-white px-3 py-1.5 text-[13px] font-semibold text-slate-900 shadow-sm dark:bg-slate-800 dark:text-slate-100'
                        : 'rounded-md px-3 py-1.5 text-[13px] font-medium text-slate-600 transition-colors hover:text-slate-900 dark:text-slate-300 dark:hover:text-white'
                    }
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span
                className="hidden sm:inline tabular-nums text-slate-500 dark:text-slate-400"
                title="Clustered structural code graph. Canonical evidence assertions and derived beliefs are counted separately in Knowledge."
              >
                {summary.node_count} nodes · {summary.edge_count} edges · {summary.community_count} groups
              </span>
              <Link href="/wiki" prefetch={false} className="ri-btn-ghost !text-xs">
                Wiki
              </Link>
              <Link href="/exports" prefetch={false} className="ri-btn-ghost !text-xs">
                Exports
              </Link>
              <button
                type="button"
                disabled={generating}
                onClick={() => void handleGenerate()}
                className="ri-btn-secondary !text-xs"
              >
                <RefreshCw size={13} aria-hidden className={generating ? 'animate-spin' : ''} />
                {generating ? 'Refreshing…' : 'Refresh graph'}
              </button>
            </div>
          </div>

          {tab === 'canvas' && (
            <div className={fullScreen ? 'fixed inset-0 z-50 flex flex-col gap-3 bg-[var(--color-bg)] p-4' : 'space-y-3'}>
              {fullScreen && (
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    Code Graph — Full Screen ({summary.node_count} nodes · {summary.edge_count} edges)
                  </span>
                  <button type="button" onClick={() => setFullScreen(false)} className="ri-btn-secondary !text-xs">
                    <X size={14} aria-hidden /> Exit (Esc)
                  </button>
                </div>
              )}

              {renderer === 'vis' && !summary.external_audit.is_raw_html_self_contained && (
                <div className="ri-surface-subtle bg-amber-50 px-3.5 py-2 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                  Legacy online viewer loads an external script and requires internet access. Switch to Interactive Graph (Offline) for self-contained viewing.
                </div>
              )}

              {renderer === 'native-offline' && nativeStabilizing && (
                <div role="status" className="ri-surface-subtle flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs text-slate-700 dark:text-slate-200">
                  <span>Arranging interactive graph layout…</span>
                  <button type="button" onClick={() => setRenderer('offline')} className="ri-btn-ghost !py-1 !text-xs text-[var(--color-accent-text)]">
                    Switch to Canvas 2D
                  </button>
                </div>
              )}

              <div className={
                fullScreen
                  ? 'grid flex-1 min-h-0 grid-cols-1 gap-4 xl:grid-cols-[1fr_360px]'
                  : wideCanvas
                    ? 'grid grid-cols-1 gap-4'
                    : 'grid grid-cols-1 gap-4 xl:grid-cols-[1fr_360px]'
              }>
                <div className="ri-surface overflow-hidden flex flex-col">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-900/[0.06] px-3.5 py-2 text-xs dark:border-slate-100/[0.07]">
                    <div className="flex flex-wrap items-center gap-3 text-slate-500 dark:text-slate-400">
                      <span className="inline-flex items-center gap-1.5">
                        <span aria-hidden className="h-2 w-2 rounded-full bg-emerald-500" />
                        {renderer === 'vis' ? 'Online viewer' : 'Offline self-contained'}
                      </span>
                      <span aria-hidden className="hidden sm:inline text-slate-300 dark:text-slate-600">·</span>
                      <span className="hidden sm:inline">Colors = detected groups · Arrows = caller → callee</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <label htmlFor="cg-renderer" className="sr-only">Graph renderer</label>
                      <select
                        id="cg-renderer"
                        name="graph_renderer"
                        value={renderer}
                        onChange={(e) => setRenderer(e.target.value as 'native-offline' | 'offline' | 'vis')}
                        className="rounded-md bg-[var(--color-surface-subtle)] px-2 py-1 text-xs font-medium text-slate-700 focus:outline-none dark:text-slate-200"
                      >
                        <option value="native-offline">Interactive (Offline)</option>
                        <option value="offline">Canvas 2D (Large Graphs)</option>
                        <option value="vis" disabled={!summary.external_audit.raw_html_exists}>
                          Legacy Viewer (Internet)
                        </option>
                      </select>
                      <button
                        type="button"
                        onClick={() => setWideCanvas((w) => !w)}
                        title={wideCanvas ? 'Show inspector' : 'Expand canvas'}
                        className="hidden xl:inline-flex items-center gap-1 rounded-md px-2 py-1 text-slate-600 hover:bg-[var(--color-surface-hover)] dark:text-slate-300"
                      >
                        {wideCanvas ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                      </button>
                      <button
                        type="button"
                        onClick={() => setFullScreen((fs) => !fs)}
                        title="Full screen"
                        aria-label="Toggle full screen graph"
                        className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-slate-600 hover:bg-[var(--color-surface-hover)] dark:text-slate-300"
                      >
                        <Fullscreen size={13} />
                      </button>
                    </div>
                  </div>
                  <iframe
                    ref={iframeRef}
                    title={`Interactive Code Graph (${renderer === 'native-offline' ? 'Offline' : renderer === 'offline' ? 'Canvas 2D' : 'Legacy Online'})`}
                    sandbox="allow-scripts"
                    src={`/api/code-graph/html?renderer=${renderer}&embed=ri&theme=${darkTheme ? 'dark' : 'light'}&v=${refreshEpoch}`}
                    className={fullScreen ? 'h-full min-h-[560px] w-full bg-white dark:bg-[#0b101b]' : 'h-[620px] w-full bg-white dark:bg-[#0b101b]'}
                  />
                </div>
                {!wideCanvas && (
                  <CanvasInspectorSidebar
                    refreshEpoch={refreshEpoch}
                    canvasSelectedLabel={canvasSelectedLabel}
                    onFocusNodeInCanvas={(lbl) => {
                      iframeRef.current?.contentWindow?.postMessage({ type: 'ri-focus-node', label: lbl }, '*');
                    }}
                    onRunQuery={(op, sym) => {
                      setFullScreen(false);
                      jumpToStructuralQuery(op, sym);
                    }}
                  />
                )}
              </div>
            </div>
          )}

          {tab === 'tree' && (
            <NativeTreePanel onInspectSymbol={jumpToStructuralQuery} />
          )}

          {tab === 'callflow' && (
            <CallflowExplorerPanel onInspectSymbol={jumpToStructuralQuery} />
          )}

          {tab === 'architecture' && (
            <ArchitectureInsightsPanel
              reportMarkdown={summary.report_markdown}
              onInspectSymbol={jumpToStructuralQuery}
            />
          )}

          {tab === 'queries' && (
            <StructuralQueryWorkbench
              key={`${prefillOp ?? 'q'}-${prefillName ?? ''}`}
              availableOps={caps?.operations}
              prefillOperation={prefillOp}
              prefillName={prefillName}
              onStaleDetected={() => { void reloadAll(); }}
            />
          )}
        </>
      )}
    </div>
  );
}

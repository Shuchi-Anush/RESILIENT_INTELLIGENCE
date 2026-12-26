'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Eye, FileDiff, GitBranch, GitMerge, Play, RefreshCw, Square } from 'lucide-react';
import {
  ApiError,
  fetchProject,
  fetchProjectChangeDiff,
  fetchProjectChangeImpact,
  fetchProjectChanges,
  fetchProjectGitStatus,
  fetchProjects,
  fetchWatchStatus,
  postMergePreview,
  postWatchStart,
  postWatchStop,
  runProjectOperationAndWait,
} from '@/lib/api/client';
import type {
  ChangeDiffDto,
  ChangeImpactDto,
  GitStatusDto,
  MergePreviewResponseDto,
  ProjectChangesDto,
  ProjectDto,
  WatchStatusDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import StatusBadge from '@/components/ui/StatusBadge';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { formatTimestampLocal } from '@/lib/utils/identifiers';
import ImpactVsAvoidedReport from '@/features/revalidation/ImpactVsAvoidedReport';

function moduleHint(relPath: string): string {
  const base = relPath.split('/').pop() ?? relPath;
  return base.replace(/\.[^.]+$/, '') || base;
}

function asErr(v: unknown): Error | ApiError {
  if (v instanceof ApiError || v instanceof Error) return v;
  return new Error(String(v));
}

export default function ChangesWorkspace({ projectId }: { projectId?: string }) {
  const { openSource } = useSourceDrawer();
  const [project, setProject] = useState<ProjectDto | null>(null);
  const [allProjects, setAllProjects] = useState<ProjectDto[]>([]);
  const [git, setGit] = useState<GitStatusDto | null>(null);
  const [changes, setChanges] = useState<ProjectChangesDto | null>(null);
  const [impact, setImpact] = useState<ChangeImpactDto | null>(null);
  const [impactError, setImpactError] = useState<Error | ApiError | null>(null);
  const [diffPath, setDiffPath] = useState<string | null>(null);
  const [diff, setDiff] = useState<ChangeDiffDto | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<Error | ApiError | null>(null);
  const [watch, setWatch] = useState<WatchStatusDto | null>(null);
  const [autoReconcile, setAutoReconcile] = useState(false);
  const [debounceSec, setDebounceSec] = useState(5);
  const [watchBusy, setWatchBusy] = useState(false);
  const [watchError, setWatchError] = useState<Error | ApiError | null>(null);
  const [mergeSelected, setMergeSelected] = useState<string[]>([]);
  const [mergeLoading, setMergeLoading] = useState(false);
  const [mergeResult, setMergeResult] = useState<MergePreviewResponseDto | null>(null);
  const [mergeError, setMergeError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);

  const activeLoad = useRef<AbortController | null>(null);

  const loadWorkspace = useCallback(async (userTriggered = false) => {
    activeLoad.current?.abort();
    const controller = new AbortController();
    activeLoad.current = controller;
    const { signal } = controller;
    setLoading(true);
    setError(null);
    setImpactError(null);
    try {
      const projList = await fetchProjects(signal);
      if (signal.aborted) return;
      setAllProjects(projList.projects);
      const indexed = projList.projects.filter((p) => p.indexed).map((p) => p.id);
      setMergeSelected((prev) => {
        const stillValid = prev.filter((id) => indexed.includes(id));
        if (stillValid.length >= 2) return stillValid;
        return indexed.slice(0, Math.min(2, indexed.length));
      });

      if (!projectId) {
        setProject(null);
        setGit(null);
        setChanges(null);
        setImpact(null);
        setWatch(null);
        return;
      }

      const [proj, chg, gitMeta, w] = await Promise.all([
        fetchProject(projectId, signal),
        fetchProjectChanges(projectId, signal),
        fetchProjectGitStatus(projectId, signal).catch(() => null),
        fetchWatchStatus(projectId, signal).catch(() => null),
      ]);
      if (signal.aborted) return;
      setProject(proj);
      setChanges(chg);
      setGit(gitMeta);
      setWatch(w);
      if (w) {
        setAutoReconcile(w.auto_reconcile);
        setDebounceSec(w.debounce_seconds);
      }
      if (proj.indexed) {
        try {
          const nextImpact = await fetchProjectChangeImpact(projectId, 100, signal);
          if (signal.aborted) return;
          setImpact(nextImpact);
          if (userTriggered && chg.modified.length + chg.added.length + chg.removed.length > 0) {
            markModuleComplete('changes-impact', 'action');
          }
        } catch (impErr) {
          if (signal.aborted) return;
          setImpact(null);
          setImpactError(asErr(impErr));
        }
      } else {
        setImpact(null);
      }
    } catch (e) {
      if (!signal.aborted) setError(asErr(e));
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    const t = window.setTimeout(() => { void loadWorkspace(); }, 0);
    return () => {
      window.clearTimeout(t);
      activeLoad.current?.abort();
    };
  }, [loadWorkspace]);

  useEffect(() => {
    if (!projectId || !watch?.enabled) return;
    const timer = window.setInterval(() => {
      fetchWatchStatus(projectId).then(setWatch).catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [projectId, watch?.enabled]);

  async function inspectDiff(path: string) {
    if (!projectId || diffLoading) return;
    setDiffPath(path);
    setDiffLoading(true);
    setDiffError(null);
    try {
      setDiff(await fetchProjectChangeDiff(projectId, path));
    } catch (e) {
      setDiff(null);
      setDiffError(asErr(e));
    } finally {
      setDiffLoading(false);
    }
  }

  async function handleRefreshReconcile() {
    if (!projectId || refreshing) return;
    setRefreshing(true);
    setError(null);
    try {
      await runProjectOperationAndWait(projectId, 'refresh');
      markModuleComplete('revalidation', 'action');
      setDiffPath(null);
      setDiff(null);
      await loadWorkspace();
    } catch (e) {
      setError(asErr(e));
    } finally {
      setRefreshing(false);
    }
  }

  async function handleWatchToggle(enable: boolean) {
    if (!projectId || watchBusy) return;
    setWatchBusy(true);
    setWatchError(null);
    try {
      const next = enable
        ? await postWatchStart(projectId, autoReconcile, debounceSec)
        : await postWatchStop(projectId);
      setWatch(next);
    } catch (e) {
      setWatchError(asErr(e));
    } finally {
      setWatchBusy(false);
    }
  }

  async function handleMergePreview() {
    if (mergeSelected.length < 2 || mergeLoading) return;
    setMergeLoading(true);
    setMergeError(null);
    try {
      setMergeResult(await postMergePreview(mergeSelected));
    } catch (e) {
      setMergeResult(null);
      setMergeError(asErr(e));
    } finally {
      setMergeLoading(false);
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-8">
        <LoadingSpinner />
        <span className="text-sm text-slate-500 dark:text-slate-400">Scanning repository changes…</span>
      </div>
    );
  }

  const changedTotal = changes ? changes.added.length + changes.modified.length + changes.removed.length : 0;
  const indexedProjects = allProjects.filter((p) => p.indexed);

  return (
    <div className="space-y-5">
      {error && <ErrorBanner error={error} onRetry={() => { void loadWorkspace(); }} />}

      {!projectId ? (
        <div className="ri-surface p-6 text-sm text-slate-600 dark:text-slate-300">
          Select a repository in the top bar or open one on{' '}
          <Link href="/" className="font-medium text-[var(--color-accent-text)] hover:underline">Overview</Link>{' '}
          to scan local edits and run targeted revalidation.
        </div>
      ) : (
        <>
          {/* Compact Unified Status Bar: Freshness vs Source Mode vs Watcher (zero half-empty NO GIT card!) */}
          <section className="ri-surface p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              <span className="font-semibold text-slate-900 dark:text-slate-100">
                {project?.name ?? 'Active repository'}
              </span>
              <StatusBadge status={changedTotal > 0 ? 'SOURCE CHANGED' : 'SNAPSHOT CURRENT'} />
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-slate-600 dark:text-slate-300">
                <GitBranch size={13} aria-hidden className="shrink-0" />
                {git?.state === 'available'
                  ? `${git.branch ?? (git.detached ? 'Detached HEAD' : 'Git')} · ${git.head?.slice(0, 8) ?? ''}`
                  : 'Byte-diff mode (non-Git folder)'}
              </span>
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-slate-600 dark:text-slate-300">
                <Eye size={13} aria-hidden className="shrink-0" />
                {watch?.enabled ? `Watcher active (${watch.state})` : 'Watcher stopped · manual scan'}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => void loadWorkspace(true)} className="ri-btn-secondary !text-xs">
                Rescan
              </button>
              <Link href="/revalidate" prefetch={false} className="ri-btn-secondary !text-xs">
                Preview changes
              </Link>
              <button
                type="button"
                disabled={refreshing || !project?.indexed || changedTotal === 0}
                onClick={() => void handleRefreshReconcile()}
                title={changedTotal === 0 ? 'No source changes to reconcile' : 'Refresh index and run targeted revalidation'}
                className={changedTotal > 0 ? 'ri-btn-primary !text-xs' : 'ri-btn-secondary !text-xs'}
              >
                <RefreshCw size={13} aria-hidden className={refreshing ? 'animate-spin' : ''} />
                {refreshing ? 'Reconciling…' : `Refresh & Reconcile (${changedTotal})`}
              </button>
            </div>
          </section>

          {/* Main Pending Changes Area */}
          <section className="ri-surface p-5 space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                  {changedTotal === 0
                    ? 'Working source matches committed snapshot'
                    : `${changedTotal} pending source ${changedTotal === 1 ? 'change' : 'changes'}`}
                </h2>
                <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-300">
                  {changedTotal === 0
                    ? 'Zero byte differences detected against Snapshot #' + (impact?.snapshot.snapshot_sequence ?? '—') + '. Edit files in an authorized folder copy, then click Rescan to inspect diffs and affected beliefs.'
                    : 'Inspect each unified diff below before running targeted revalidation.'}
                </p>
              </div>
              {impact && changedTotal > 0 && (
                <span className="tabular-nums text-xs text-slate-600 dark:text-slate-300">
                  {impact.matched_file_count} matched · {impact.nodes_in_changed_files} graph nodes · {impact.community_count} {impact.community_count === 1 ? 'group' : 'groups'}
                </span>
              )}
            </div>

            {impactError && <ErrorBanner error={impactError} />}

            {changes && changedTotal > 0 && (
              <div className="grid gap-4 md:grid-cols-3">
                {(['added', 'modified', 'removed'] as const).map((kind) => (
                  <div key={kind} className="ri-surface-subtle p-3.5 space-y-2">
                    <h3 className="text-xs font-semibold capitalize text-slate-700 dark:text-slate-200">
                      {kind} ({changes[kind].length})
                    </h3>
                    {changes[kind].length === 0 ? (
                      <p className="text-xs text-slate-400">None</p>
                    ) : (
                      <ul className="max-h-60 divide-y divide-slate-900/[0.06] overflow-y-auto text-xs dark:divide-slate-100/[0.07]">
                        {changes[kind].map((relPath) => (
                          <li key={relPath} className="py-2 space-y-1">
                            <div className="break-all font-mono text-slate-900 dark:text-slate-100">{relPath}</div>
                            <div className="flex flex-wrap gap-3 text-[11.5px] font-medium">
                              <button type="button" onClick={() => void inspectDiff(relPath)} className="inline-flex items-center gap-1 text-[var(--color-accent-text)] hover:underline">
                                <FileDiff size={12} aria-hidden /> Diff
                              </button>
                              {kind !== 'added' && (
                                <>
                                  <button type="button" onClick={() => openSource(relPath, 1, projectId)} className="text-slate-600 hover:underline dark:text-slate-300">
                                    Source
                                  </button>
                                  <Link href={'/explore?tab=queries&op=affected&name=' + encodeURIComponent(moduleHint(relPath))} prefetch={false} className="text-amber-700 hover:underline dark:text-amber-300">
                                    Impact
                                  </Link>
                                </>
                              )}
                            </div>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}
              </div>
            )}

            {diffPath && (
              <div className="ri-surface-subtle p-4 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-slate-900 dark:text-slate-100">
                    {diffPath}{diff ? ` (+${diff.added_lines} / −${diff.removed_lines})` : ''}
                  </span>
                  <button type="button" onClick={() => { setDiffPath(null); setDiff(null); }} className="ri-btn-ghost !py-1 !text-xs">
                    Close diff
                  </button>
                </div>
                {diffLoading && <LoadingSpinner />}
                {diffError && <ErrorBanner error={diffError} />}
                {diff && (
                  <pre className="max-h-72 overflow-auto rounded-lg bg-white p-3 font-mono text-[11.5px] leading-relaxed dark:bg-[#0b101b]">
                    {diff.diff_lines.length === 0 ? (
                      <span className="text-slate-500">No text hunk differences ({diff.change}).</span>
                    ) : (
                      diff.diff_lines.map((line, i) => {
                        const cls = line.startsWith('+') && !line.startsWith('+++')
                          ? 'block bg-emerald-50 text-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200'
                          : line.startsWith('-') && !line.startsWith('---')
                            ? 'block bg-rose-50 text-rose-900 dark:bg-rose-950/50 dark:text-rose-200'
                            : line.startsWith('@@')
                              ? 'block text-blue-700 dark:text-blue-300'
                              : 'block text-slate-700 dark:text-slate-300';
                        return <span key={i} className={cls}>{line}</span>;
                      })
                    )}
                  </pre>
                )}
              </div>
            )}

            <div className="flex flex-wrap gap-x-5 gap-y-2 border-t border-slate-900/[0.06] pt-3 text-xs font-medium text-[var(--color-accent-text)] dark:border-slate-100/[0.07]">
              <Link href="/research" prefetch={false} className="hover:underline">Compare targeted vs. full receipts →</Link>
              <Link href="/timeline" prefetch={false} className="hover:underline">Inspect temporal history →</Link>
              <Link href="/knowledge" prefetch={false} className="hover:underline">Inspect Knowledge DAG →</Link>
              <Link href="/revalidate#derived-rules" prefetch={false} className="hover:underline">Create derived rule →</Link>
            </div>
          </section>

          {project?.operation?.result?.reconciliation && (
            <ImpactVsAvoidedReport result={project.operation.result.reconciliation} />
          )}

          {/* Optional Automatic Watcher Settings (collapsed by default — no competing primary button!) */}
          <details className="ri-surface p-4 text-xs">
            <summary className="cursor-pointer select-none font-semibold text-slate-800 dark:text-slate-100">
              Automatic Source Watcher (opt-in)
              <span className="ml-2 font-normal text-slate-500 dark:text-slate-400">
                {watch?.enabled ? `Active · ${watch.state}` : 'Stopped · manual refresh'}
              </span>
            </summary>
            <div className="mt-3 space-y-3 pt-2 border-t border-slate-900/[0.06] dark:border-slate-100/[0.07]">
              <p className="text-slate-600 dark:text-slate-300">
                Poll the original folder automatically when editing files outside RI. Works identically for Git and non-Git folders.
              </p>
              {watchError && <ErrorBanner error={watchError} />}
              <div className="flex flex-wrap items-center gap-4">
                <label className="inline-flex items-center gap-1.5 text-slate-700 dark:text-slate-200">
                  <input type="checkbox" checked={autoReconcile} onChange={(e) => setAutoReconcile(e.target.checked)} disabled={Boolean(watch?.enabled)} />
                  Auto-reconcile after debounce
                </label>
                <label className="inline-flex items-center gap-1.5 text-slate-700 dark:text-slate-200">
                  Debounce (s)
                  <input
                    type="number"
                    min={2}
                    max={30}
                    value={debounceSec}
                    onChange={(e) => setDebounceSec(Math.max(2, Math.min(30, Number(e.target.value) || 5)))}
                    disabled={Boolean(watch?.enabled)}
                    className="w-16 rounded-md bg-[var(--color-surface-subtle)] px-2 py-1 tabular-nums"
                  />
                </label>
                {watch?.enabled ? (
                  <button type="button" disabled={watchBusy} onClick={() => void handleWatchToggle(false)} className="ri-btn-secondary !text-xs text-red-700 dark:text-red-300">
                    <Square size={12} aria-hidden /> Stop watcher
                  </button>
                ) : (
                  <button type="button" disabled={watchBusy || !project?.indexed} onClick={() => void handleWatchToggle(true)} className="ri-btn-secondary !text-xs">
                    <Play size={12} aria-hidden /> Start watcher
                  </button>
                )}
              </div>
              {watch?.last_checked_at && (
                <p className="text-slate-500 dark:text-slate-400">
                  Last checked {formatTimestampLocal(watch.last_checked_at).local}
                  {watch.last_error ? ` · error: ${watch.last_error}` : ''}
                </p>
              )}
            </div>
          </details>
        </>
      )}

      {/* Advanced cross-repo merge tucked out of the main Changes flow */}
      {indexedProjects.length >= 2 && (
        <details className="ri-surface p-4 text-xs">
          <summary className="cursor-pointer select-none font-semibold text-slate-800 dark:text-slate-100">
            <span className="inline-flex items-center gap-1.5">
              <GitMerge size={14} aria-hidden /> Advanced: Cross-repository graph merge preview
            </span>
          </summary>
          <div className="mt-3 space-y-3 border-t border-slate-900/[0.06] pt-3 dark:border-slate-100/[0.07]">
            <p className="text-slate-600 dark:text-slate-300">
              Combines 2–4 indexed snapshots in memory for exploratory cross-repo comparison without modifying any ledger.
            </p>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-2">
                {indexedProjects.map((p) => {
                  const checked = mergeSelected.includes(p.id);
                  return (
                    <label key={p.id} className="inline-flex items-center gap-1.5 rounded-md bg-[var(--color-surface-subtle)] px-2.5 py-1.5">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) => {
                          setMergeSelected((prev) =>
                            e.target.checked ? [...prev, p.id].slice(0, 4) : prev.filter((id) => id !== p.id),
                          );
                        }}
                      />
                      <span className="font-medium text-slate-800 dark:text-slate-200">{p.name}</span>
                    </label>
                  );
                })}
              </div>
              <button
                type="button"
                disabled={mergeSelected.length < 2 || mergeSelected.length > 4 || mergeLoading}
                onClick={() => void handleMergePreview()}
                className="ri-btn-secondary !text-xs"
              >
                {mergeLoading ? 'Merging…' : `Preview merge (${mergeSelected.length})`}
              </button>
            </div>
            {mergeError && <ErrorBanner error={mergeError} />}
            {mergeResult && (
              <div className="ri-surface-subtle p-3 space-y-2">
                <p className="font-semibold text-slate-900 dark:text-slate-100 tabular-nums">
                  {mergeResult.merged_nodes.toLocaleString()} nodes · {mergeResult.merged_edges.toLocaleString()} edges · {mergeResult.cross_repo_calls} cross-repo call {mergeResult.cross_repo_calls === 1 ? 'link' : 'links'}
                </p>
                <p className="text-amber-800 dark:text-amber-200">{mergeResult.caveat}</p>
              </div>
            )}
          </div>
        </details>
      )}
    </div>
  );
}

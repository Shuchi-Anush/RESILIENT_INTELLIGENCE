'use client';

import { ArrowRight, CheckCircle2, Circle, Compass, Plus, RefreshCw, Search, FileCode2, X } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import ImpactVsAvoidedReport from '@/features/revalidation/ImpactVsAvoidedReport';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { buildProjectStarters, formatTimestampLocal, isCallableHubLabel } from '@/lib/utils/identifiers';
import {
  ApiError,
  cancelProjectOperation,
  fetchCodeGraphSummary,
  fetchGraphifyArchitecture,
  fetchProject,
  fetchProjectChanges,
  fetchProjects,
  fetchProjectSources,
  fetchStatus,
  importProject,
  startProjectOperation,
} from '@/lib/api/client';
import {
  readBrowserProjectId,
  subscribeProjectChange,
  writeBrowserProjectId,
} from '@/lib/api/projectScope';
import type {
  ArchitectureDto,
  CodeGraphSummaryDto,
  ProjectChangesDto,
  ProjectDto,
  ProjectOperationDto,
  ProjectSourcesDto,
  StatusResponseDto,
} from '@/lib/api/types';

interface Props {
  initialProjectId?: string;
  initialPath?: string;
  initialLine: number;
  changesView: boolean;
}

const STAGE_ORDER = ['queued', 'copying', 'indexing', 'revalidating', 'presentation', 'complete'];
const stages: Record<string, string> = {
  queued: 'Waiting in queue',
  copying: 'Copying repository snapshot',
  indexing: 'Analyzing source structure & evidence',
  revalidating: 'Reconciling beliefs & dependencies',
  presentation: 'Preparing interactive visualization',
  complete: 'Snapshot committed',
};

function busy(operation: ProjectOperationDto | null | undefined): boolean {
  return operation?.state === 'queued' || operation?.state === 'running';
}

function operationText(operation: ProjectOperationDto): string {
  if (busy(operation)) return stages[operation.stage] ?? 'Processing operation';
  if (operation.state === 'succeeded') return operation.kind === 'index' ? 'Index ready' : 'Snapshot refreshed';
  if (operation.state === 'interrupted') return 'Interrupted before completion — restart safely.';
  if (operation.state === 'failed') return 'Operation failed';
  return 'Operation cancelled';
}

function asError(value: unknown): Error {
  return value instanceof Error ? value : new Error(String(value));
}

function QuickFileBrowser({ projectId, indexed }: { projectId: string; indexed: boolean }) {
  const { openSource } = useSourceDrawer();
  const [prefix, setPrefix] = useState('');
  const [offset, setOffset] = useState(0);
  const [files, setFiles] = useState<ProjectSourcesDto | null>(null);
  const [err, setErr] = useState<Error | null>(null);

  useEffect(() => {
    const req = new AbortController();
    const timer = window.setTimeout(() => {
      fetchProjectSources(projectId, prefix, offset, req.signal)
        .then((res) => {
          setFiles(res);
          setErr(null);
        })
        .catch((f: Error) => {
          if (!req.signal.aborted) setErr(f);
        });
    }, prefix ? 140 : 0);
    return () => {
      window.clearTimeout(timer);
      req.abort();
    };
  }, [projectId, prefix, offset]);

  return (
    <section className="ri-surface p-5 flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold text-slate-900 dark:text-slate-100">Source Files</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Click any file to open it inline without leaving your context.
          </p>
        </div>
        {files && (
          <span className="shrink-0 whitespace-nowrap tabular-nums text-xs font-medium text-slate-500 dark:text-slate-400">
            {files.total} {files.total === 1 ? 'file' : 'files'}
          </span>
        )}
      </div>

      <label className="flex items-center gap-2 rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 text-sm text-slate-600 focus-within:ring-2 focus-within:ring-[var(--color-focus)] dark:text-slate-300">
        <Search size={14} aria-hidden className="shrink-0" />
        <span className="sr-only">Filter source files</span>
        <input
          id="overview-file-filter"
          name="overview_file_filter"
          value={prefix}
          maxLength={260}
          placeholder="Filter by file path…"
          onChange={(e) => {
            setPrefix(e.target.value);
            setOffset(0);
          }}
          className="w-full min-w-0 bg-transparent text-[13px] text-slate-900 focus:outline-none dark:text-slate-100"
        />
      </label>

      {err && <ErrorBanner error={err} />}
      {!files && !err && <LoadingSpinner />}
      {files && files.files.length === 0 && (
        <p className="py-4 text-sm text-slate-500 dark:text-slate-400">No files matched &ldquo;{prefix}&rdquo;.</p>
      )}
      {files && files.files.length > 0 && (
        <ul className="max-h-72 divide-y divide-slate-900/[0.05] overflow-y-auto dark:divide-slate-100/[0.06]">
          {files.files.map((f) => (
            <li key={f.path} className="flex items-center justify-between gap-2 py-1.5">
              <button
                type="button"
                onClick={() => openSource(f.path, 1, projectId)}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1.5 py-1 text-left transition-colors hover:bg-[var(--color-surface-hover)]"
              >
                <FileCode2 size={14} aria-hidden className="shrink-0 text-slate-400 dark:text-slate-500" />
                <span className="truncate font-mono text-[12.5px] text-slate-800 dark:text-slate-200">{f.path}</span>
              </button>
              {indexed && (
                <Link
                  href={`/evidence?source_file=${encodeURIComponent(f.path)}`}
                  prefetch={false}
                  className="shrink-0 px-1.5 text-[11.5px] font-medium text-slate-500 hover:text-[var(--color-accent-text)] hover:underline dark:text-slate-400"
                >
                  Evidence
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
      {files && files.total > files.limit && (
        <div className="flex justify-between pt-1 text-xs font-medium text-[var(--color-accent-text)]">
          <button type="button" disabled={files.offset <= 0} className="disabled:opacity-40" onClick={() => setOffset(Math.max(0, files.offset - files.limit))}>
            Previous
          </button>
          <button type="button" disabled={files.offset + files.limit >= files.total} className="disabled:opacity-40" onClick={() => setOffset(files.offset + files.limit)}>
            Next
          </button>
        </div>
      )}
    </section>
  );
}

function LegacyChangesEmbed({
  project,
  disabled,
  onTriggerRefresh,
}: {
  project: ProjectDto;
  disabled: boolean;
  onTriggerRefresh: () => void;
}) {
  const { openSource } = useSourceDrawer();
  const [changes, setChanges] = useState<ProjectChangesDto | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  async function checkChanges() {
    setChecking(true);
    setError(null);
    try {
      setChanges(await fetchProjectChanges(project.id));
    } catch (value) {
      setError(asError(value));
    } finally {
      setChecking(false);
    }
  }

  const totalPending = changes ? changes.added.length + changes.modified.length + changes.removed.length : 0;

  return (
    <div className="ri-surface p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-semibold text-slate-900 dark:text-slate-100">Quick Change Scan</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            Compares eligible files against the last indexed copy without mutating the snapshot.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="ri-btn-secondary" disabled={checking || disabled} onClick={() => void checkChanges()}>
            {checking ? 'Scanning…' : 'Check for changes'}
          </button>
          {totalPending > 0 && project.indexed && (
            <button type="button" className="ri-btn-primary" disabled={disabled} onClick={onTriggerRefresh}>
              <RefreshCw size={14} aria-hidden /> Refresh ({totalPending})
            </button>
          )}
        </div>
      </div>
      {error && <ErrorBanner error={error} />}
      {changes && totalPending === 0 && (
        <p className="ri-surface-subtle px-3.5 py-2.5 text-sm text-slate-600 dark:text-slate-300">
          No uncommitted source differences detected.
        </p>
      )}
      {changes && totalPending > 0 && (
        <ul className="divide-y divide-slate-900/[0.06] text-xs dark:divide-slate-100/[0.07]">
          {(['added', 'modified', 'removed'] as const).flatMap((k) =>
            changes[k].map((rel) => (
              <li key={`${k}:${rel}`} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="font-mono text-slate-800 dark:text-slate-200">{rel}</span>
                <div className="flex items-center gap-3">
                  <span className="capitalize text-slate-500">{k}</span>
                  {k !== 'added' && (
                    <button type="button" onClick={() => openSource(rel, 1, project.id)} className="text-[var(--color-accent-text)] hover:underline">
                      Open source
                    </button>
                  )}
                </div>
              </li>
            )),
          )}
        </ul>
      )}
      {project.operation?.result?.reconciliation && (
        <ImpactVsAvoidedReport result={project.operation.result.reconciliation} />
      )}
    </div>
  );
}

export default function ProjectWorkspace({ initialProjectId, initialPath, initialLine, changesView }: Props) {
  const router = useRouter();
  const { openSource } = useSourceDrawer();
  const [projects, setProjects] = useState<ProjectDto[] | null>(null);
  const [importEnabled, setImportEnabled] = useState(true);
  const [selectedId, setSelectedId] = useState(initialProjectId);
  const [path, setPath] = useState('');
  const [name, setName] = useState('');
  const [showImport, setShowImport] = useState(false);
  useEffect(() => {
    if (!showImport) return;
    const previous = document.activeElement;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"][aria-label="Add repository"]');
    const focusable = () => Array.from(dialog?.querySelectorAll<HTMLElement>('input:enabled,button:enabled,a[href]') ?? []);
    (dialog?.querySelector<HTMLElement>('input:enabled') ?? focusable()[0])?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setShowImport(false);
      if (e.key !== 'Tab') return;
      const controls = focusable();
      const first = controls[0], last = controls.at(-1);
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
      if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    }
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, [showImport]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [staleSelectionNotice, setStaleSelectionNotice] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [quickQuestion, setQuickQuestion] = useState('');
  const [snapshotStatus, setSnapshotStatus] = useState<StatusResponseDto | null>(null);
  const [graphSummary, setGraphSummary] = useState<CodeGraphSummaryDto | null>(null);
  const [archSummary, setArchSummary] = useState<ArchitectureDto | null>(null);

  const selected = projects?.find((p) => p.id === selectedId);
  const operation = selected?.operation;
  const activeOperation = busy(operation);
  const selectionExists = Boolean(selected);

  // If landed with legacy /?path=...&line=... open the inline Source Drawer smoothly.
  useEffect(() => {
    if (initialPath && selectedId && selectionExists) {
      openSource(initialPath, initialLine, selectedId);
    }
  }, [initialPath, initialLine, selectedId, selectionExists, openSource]);

  useEffect(() => {
    const req = new AbortController();
    fetchProjects(req.signal)
      .then((res) => {
        if (req.signal.aborted) return;
        const stored = readBrowserProjectId();
        if (stored && !res.projects.some(p => p.id === stored)) {
          writeBrowserProjectId(undefined);
          setSelectedId(undefined);
          setStaleSelectionNotice('Your previously selected repository is no longer available. Choose a saved repository below.');
        }
        setProjects(res.projects);
        setImportEnabled(Boolean(res.import_enabled));
      })
      .catch((f: Error) => {
        if (!req.signal.aborted) setError(f);
      });
    return () => req.abort();
  }, [reload]);

  useEffect(() => {
    return subscribeProjectChange(() => {
      const next = readBrowserProjectId();
      setSelectedId((cur) => (next !== cur ? next : cur));
      setSnapshotStatus(null);
      setGraphSummary(null);
      setArchSummary(null);
    });
  }, []);

  useEffect(() => {
    if (!selectedId || !selectionExists) return;
    const req = new AbortController();
    let timer = 0;
    async function poll(id: string) {
      try {
        const latest = await fetchProject(id, req.signal);
        if (req.signal.aborted) return;
        setProjects((all) => all?.map((item) => (item.id === id ? latest : item)) ?? [latest]);
        if (latest.indexed && latest.operation?.state === 'succeeded') {
          if (activeOperation) {
            markModuleComplete('index-repo', 'action');
            window.dispatchEvent(new Event('ri-project-change'));
          }
        }
        if (busy(latest.operation)) timer = window.setTimeout(() => void poll(id), 1250);
      } catch (failure) {
        if (req.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 404) {
          writeBrowserProjectId(undefined);
          setSelectedId(undefined);
          setSnapshotStatus(null);
          setGraphSummary(null);
          setArchSummary(null);
          setError(null);
          setStaleSelectionNotice(
            'Your previously selected repository is no longer available in this workspace. Choose a saved repository below.',
          );
          return;
        }
        setError(asError(failure));
        if (activeOperation) timer = window.setTimeout(() => void poll(id), 3000);
      }
    }
    void poll(selectedId);
    return () => {
      req.abort();
      window.clearTimeout(timer);
    };
  }, [selectedId, selectionExists, activeOperation, reload]);

  useEffect(() => {
    if (!selectedId || !selected?.indexed || activeOperation) return;
    let active = true;
    Promise.all([
      fetchStatus({ bypassCache: true }).catch(() => null),
      fetchCodeGraphSummary().catch(() => null),
      fetchGraphifyArchitecture(null, { bypassCache: true }).catch(() => null),
    ]).then(([st, cg, arch]) => {
      if (!active) return;
      setSnapshotStatus(st);
      setGraphSummary(cg);
      setArchSummary(arch);
    });
    return () => { active = false; };
  }, [selectedId, selected?.indexed, activeOperation, selected?.operation?.id]);

  function openProject(project: ProjectDto) {
    if (project.id !== selectedId) {
      setSnapshotStatus(null);
      setGraphSummary(null);
      setArchSummary(null);
    }
    writeBrowserProjectId(project.id);
    setSelectedId(project.id);
    setStaleSelectionNotice(null);
    setError(null);
  }

  async function handleImport(ev: React.FormEvent) {
    ev.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const project = await importProject(path.trim(), name.trim() || undefined);
      setProjects((all) => [...(all ?? []).filter((item) => item.id !== project.id), project]);
      markModuleComplete('workspace-import', 'action');
      openProject(project);
      setPath('');
      setName('');
      setShowImport(false);
    } catch (f) {
      setError(asError(f));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleOperation(action: 'index' | 'refresh' | 'cancel') {
    if (!selected || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const res =
        action === 'cancel'
          ? await cancelProjectOperation(selected.id, selected.operation!.id)
          : await startProjectOperation(selected.id, action);
      setProjects((all) => all?.map((item) => (item.id === selected.id ? { ...item, operation: res } : item)) ?? null);
      if (action === 'refresh') markModuleComplete('revalidation', 'action');
      setReload((n) => n + 1);
    } catch (f) {
      setError(asError(f));
    } finally {
      setSubmitting(false);
    }
  }

  const starters = buildProjectStarters({
    hubs: (archSummary?.highly_connected ?? []).map((h) => ({
      label: typeof h.label === 'string' ? h.label : null,
      id: typeof h.id === 'string' ? h.id : null,
    })),
  }).slice(0, 3);

  const activeStageIndex = operation ? STAGE_ORDER.indexOf(operation.stage) : -1;
  const updatedFmt = formatTimestampLocal(snapshotStatus?.last_system_time);
  const derivedCount = snapshotStatus
    ? Object.entries(snapshotStatus.stats ?? {}).reduce((acc, [k, v]) => (k.startsWith('derived') ? acc + v : acc), 0)
    : 0;

  return (
    <div className="space-y-6">
      {/* Add Repository Modal */}
      {showImport && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div aria-hidden="true" onClick={() => setShowImport(false)} className="fixed inset-0 bg-slate-950/35 backdrop-blur-[1px]" />
          <div role="dialog" aria-modal="true" aria-label="Add repository" className="ri-surface-elevated relative z-10 w-full max-w-lg p-6 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">Add a local repository</h2>
                <p className="mt-0.5 text-sm text-slate-600 dark:text-slate-300">
                  RI creates an isolated copy inside its workspace. Your original folder is never modified.
                </p>
              </div>
              <button type="button" onClick={() => setShowImport(false)} aria-label="Close add repository dialog" className="ri-btn-ghost !p-1.5">
                <X size={16} />
              </button>
            </div>
            {!importEnabled && (
              <div className="ri-surface-subtle bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                Adding new folders is currently restricted to protect local files. Restart the launcher with{' '}
                <code className="font-mono">--import-root &lt;directory&gt;</code> to permit another folder.
              </div>
            )}
            <form className="space-y-3" onSubmit={(ev) => void handleImport(ev)}>
              <label className="block space-y-1 text-xs font-medium text-slate-700 dark:text-slate-200">
                <span>Local folder path RI is permitted to read</span>
                <input
                  id="import-folder-path"
                  name="folder_path"
                  value={path}
                  onChange={(e) => setPath(e.target.value)}
                  autoComplete="off"
                  required
                  disabled={!importEnabled}
                  placeholder="D:\path\to\repository"
                  className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 font-mono text-xs text-slate-900 ring-1 ring-inset ring-slate-900/10 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] disabled:opacity-50 dark:text-slate-100 dark:ring-white/10"
                />
              </label>
              <label className="block space-y-1 text-xs font-medium text-slate-700 dark:text-slate-200">
                <span>Display name (optional)</span>
                <input
                  id="import-display-name"
                  name="display_name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  maxLength={100}
                  disabled={!importEnabled}
                  placeholder="my-service"
                  className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 text-sm text-slate-900 ring-1 ring-inset ring-slate-900/10 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] disabled:opacity-50 dark:text-slate-100 dark:ring-white/10"
                />
              </label>
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setShowImport(false)} className="ri-btn-secondary">Cancel</button>
                <button type="submit" className="ri-btn-primary" disabled={!importEnabled || submitting || !path.trim()}>
                  {submitting ? 'Adding…' : 'Add repository'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {staleSelectionNotice && (
        <div role="status" className="ri-surface-subtle flex flex-wrap items-center justify-between gap-2 bg-amber-50 px-4 py-2.5 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
          <span>{staleSelectionNotice}</span>
          <button type="button" onClick={() => setStaleSelectionNotice(null)} className="ri-btn-ghost !py-1 !text-xs">Dismiss</button>
        </div>
      )}

      {error && <ErrorBanner error={error} onRetry={() => { setError(null); setReload((n) => n + 1); }} />}

      {/* Empty / Unselected Calm Welcome */}
      {projects === null ? (
        !error && <LoadingSpinner />
      ) : !selected ? (
        <div className="mx-auto max-w-4xl py-6 space-y-8">
          <div className="space-y-3 text-center">
            <h1 className="text-[2rem] sm:text-[2.25rem] font-semibold leading-[1.12] text-slate-900 dark:text-slate-100">
              Understand code that keeps changing.
            </h1>
            <p className="mx-auto max-w-[56ch] text-[15.5px] leading-relaxed text-slate-600 dark:text-slate-300">
              Resilient Intelligence connects structural code analysis to a source-grounded, time-aware belief ledger—so when one file changes, you know exactly what still holds and why.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
              <button type="button" onClick={() => setShowImport(true)} className="ri-btn-primary !px-4 !py-2.5">
                <Plus size={16} aria-hidden /> Add repository
              </button>
              <Link href="/academy" prefetch={false} className="ri-btn-secondary !px-4 !py-2.5">
                Open walkthrough
              </Link>
            </div>
          </div>

          {projects.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                Saved repositories ({projects.length})
              </h2>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {projects.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => openProject(p)}
                    className="ri-surface p-4 text-left transition-shadow hover:shadow-md"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-slate-900 dark:text-slate-100">{p.name}</span>
                      <span className={p.indexed ? 'text-xs font-medium text-emerald-700 dark:text-emerald-400' : 'text-xs text-slate-500'}>
                        {p.indexed ? 'Indexed' : 'Ready to index'}
                      </span>
                    </div>
                    <p className="mt-1 truncate font-mono text-[11.5px] text-slate-500 dark:text-slate-400">{p.path}</p>
                  </button>
                ))}
              </div>
            </section>
          )}
        </div>
      ) : (
        /* Editorial Active Repository Briefing — Zero wireframe box-soup! */
        <div className="space-y-6">
          {/* Hero Row */}
          <header className="flex flex-wrap items-end justify-between gap-4">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2.5 text-xs text-slate-600 dark:text-slate-300">
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <span
                    aria-hidden
                    className={
                      selected.indexed && !snapshotStatus?.derived_pending
                        ? 'h-2 w-2 rounded-full bg-emerald-500'
                        : 'h-2 w-2 rounded-full bg-amber-500'
                    }
                  />
                  {selected.indexed
                    ? snapshotStatus?.derived_pending
                      ? 'Revalidation pending'
                      : 'Indexed'
                    : 'Not indexed yet'}
                </span>
                {graphSummary?.status === 'available' && (
                  <>
                    <span aria-hidden className="hidden sm:inline text-slate-300 dark:text-slate-600">·</span>
                    <span className="tabular-nums">Snapshot #{archSummary?.snapshot.snapshot_sequence ?? 1}</span>
                  </>
                )}
                {snapshotStatus?.last_system_time && (
                  <>
                    <span aria-hidden className="hidden sm:inline text-slate-300 dark:text-slate-600">·</span>
                    <span className="tabular-nums" title={`UTC: ${updatedFmt.utc}`}>
                      Updated {updatedFmt.local}
                    </span>
                  </>
                )}
              </div>
              <h1 className="text-[1.85rem] sm:text-[2.1rem] font-semibold leading-[1.12] text-slate-900 dark:text-slate-100">
                {changesView ? `${selected.name} — Changes` : selected.name}
              </h1>
              <details className="text-xs text-slate-500 dark:text-slate-400">
                <summary className="cursor-pointer select-none hover:underline">Repository location</summary>
                <p className="mt-1 break-all font-mono text-[11.5px]">{selected.path}</p>
              </details>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => setShowImport(true)} className="ri-btn-secondary">
                <Plus size={15} aria-hidden /> Add repository
              </button>
              <button
                type="button"
                className="ri-btn-primary"
                disabled={activeOperation || submitting}
                onClick={() => void handleOperation(selected.indexed ? 'refresh' : 'index')}
              >
                <RefreshCw size={14} aria-hidden className={activeOperation ? 'animate-spin' : ''} />
                {selected.indexed ? 'Refresh index' : 'Index repository'}
              </button>
            </div>
          </header>

          {/* Live operation progress */}
          {activeOperation && operation && (
            <div aria-live="polite" className="ri-surface p-4 flex flex-wrap items-center justify-between gap-3 text-sm">
              <div className="flex items-center gap-2.5">
                <LoadingSpinner />
                <span className="font-medium text-slate-800 dark:text-slate-100">{operationText(operation)}</span>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  Step {Math.max(1, activeStageIndex + 1)} of {STAGE_ORDER.length}
                </span>
              </div>
              {operation.state === 'queued' && (
                <button type="button" disabled={submitting} className="ri-btn-secondary" onClick={() => void handleOperation('cancel')}>
                  Cancel
                </button>
              )}
            </div>
          )}

          {changesView ? (
            <LegacyChangesEmbed
              project={selected}
              disabled={activeOperation}
              onTriggerRefresh={() => void handleOperation('refresh')}
            />
          ) : selected.indexed && !activeOperation ? (
            <>
              {/* 4-Figure Duality Strip (ONE elevated surface, hairline vertical dividers — zero nested boxes!) */}
              <section
                aria-label="Repository intelligence summary"
                className="ri-surface grid divide-y divide-slate-900/[0.07] sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x dark:divide-slate-100/[0.08]"
              >
                <Link href="/explore" prefetch={false} className="group block p-5 transition-colors hover:bg-slate-900/[0.02] dark:hover:bg-white/[0.03] first:rounded-l-[0.875rem]">
                  <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Code Graph</div>
                  <div className="mt-1.5 flex items-baseline gap-2">
                    <span className="text-[1.75rem] font-semibold tabular-nums leading-none text-slate-900 dark:text-slate-100">
                      {graphSummary?.status === 'available' ? graphSummary.node_count : '—'}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      nodes · {graphSummary?.edge_count ?? 0} edges · {graphSummary?.community_count ?? 0} groups
                    </span>
                  </div>
                  <span className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent-text)] group-hover:underline">
                    Explore architecture <ArrowRight size={12} aria-hidden />
                  </span>
                </Link>

                <Link href="/evidence" prefetch={false} className="group block p-5 transition-colors hover:bg-slate-900/[0.02] dark:hover:bg-white/[0.03]">
                  <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Evidence Facts</div>
                  <div className="mt-1.5 flex items-baseline gap-2">
                    <span className="text-[1.75rem] font-semibold tabular-nums leading-none text-slate-900 dark:text-slate-100">
                      {snapshotStatus?.total_assertions ?? '—'}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">source-scoped assertions</span>
                  </div>
                  <span className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent-text)] group-hover:underline">
                    Inspect evidence <ArrowRight size={12} aria-hidden />
                  </span>
                </Link>

                <Link href="/knowledge" prefetch={false} className="group block p-5 transition-colors hover:bg-slate-900/[0.02] dark:hover:bg-white/[0.03]">
                  <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Belief Ledger</div>
                  <div className="mt-1.5 flex items-baseline gap-2">
                    <span className="text-[1.75rem] font-semibold tabular-nums leading-none text-slate-900 dark:text-slate-100">
                      {snapshotStatus?.total_beliefs ?? '—'}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">
                      current beliefs{derivedCount > 0 ? ` (${derivedCount} derived)` : ''}
                    </span>
                  </div>
                  <span className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent-text)] group-hover:underline">
                    Trace dependencies <ArrowRight size={12} aria-hidden />
                  </span>
                </Link>

                <Link href="/changes" prefetch={false} className="group block p-5 transition-colors hover:bg-slate-900/[0.02] dark:hover:bg-white/[0.03] last:rounded-r-[0.875rem]">
                  <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Change Readiness</div>
                  <div className="mt-1.5 flex items-baseline gap-2">
                    <span className="text-[1.35rem] font-semibold leading-none text-emerald-700 dark:text-emerald-400">
                      {snapshotStatus?.derived_pending ? 'Pending' : 'Ready'}
                    </span>
                    <span className="text-xs text-slate-500 dark:text-slate-400">· diff &amp; targeted revalidation</span>
                  </div>
                  <span className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent-text)] group-hover:underline">
                    Review changes <ArrowRight size={12} aria-hidden />
                  </span>
                </Link>
              </section>

              {/* Examiner-clear 1-line Provenance Note */}
              <p className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-slate-500 dark:text-slate-400">
                <span>
                  Persisted in an isolated local SQLite ledger. Code graph edges orient exploration; semantic belief support and revalidation are tracked separately in{' '}
                  <Link href="/knowledge" prefetch={false} className="font-medium text-slate-700 hover:underline dark:text-slate-200">Knowledge</Link>
                  {' '}and{' '}
                  <Link href="/research" prefetch={false} className="font-medium text-slate-700 hover:underline dark:text-slate-200">Research Lab</Link>.
                </span>
                <Link href="/settings#licenses" prefetch={false} className="hover:underline">
                  How RI differs from upstream extraction →
                </Link>
              </p>

              {/* Direct Ask RI Prompt Bar */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const q = quickQuestion.trim();
                  if (q) router.push(`/ask?q=${encodeURIComponent(q)}`);
                }}
                className="ri-surface p-4 space-y-3"
              >
                <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
                  <label htmlFor="overview-ask" className="sr-only">Ask a grounded question about {selected.name}</label>
                  <input
                    id="overview-ask"
                    name="overview_ask"
                    type="text"
                    value={quickQuestion}
                    onChange={(e) => setQuickQuestion(e.target.value)}
                    placeholder={`Ask about ${selected.name}…`}
                    className="flex-1 rounded-lg bg-[var(--color-surface-subtle)] px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] dark:text-slate-100 dark:placeholder:text-slate-400"
                  />
                  <button type="submit" disabled={!quickQuestion.trim()} className="ri-btn-secondary !py-2.5 !px-4">
                    Ask RI <ArrowRight size={14} aria-hidden />
                  </button>
                </div>
                {starters.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-slate-500 dark:text-slate-400">Try asking:</span>
                    {starters.map((s) => (
                      <Link
                        key={s.prompt}
                        href={`/ask?q=${encodeURIComponent(s.prompt)}`}
                        prefetch={false}
                        className="rounded-full bg-[var(--color-surface-subtle)] px-3 py-1 text-slate-700 transition-colors hover:bg-[var(--color-surface-hover)] hover:text-slate-900 dark:text-slate-200"
                      >
                        {s.prompt}
                      </Link>
                    ))}
                  </div>
                )}
              </form>

              {/* Calm Two-Column Start Here: Entry Points & Spacious Source Browser */}
              <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
                <section className="ri-surface p-5 space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h2 className="text-[15px] font-semibold text-slate-900 dark:text-slate-100">
                        Key Entry Points &amp; Hubs
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Most-connected symbols extracted from this snapshot.
                      </p>
                    </div>
                    <Link href="/explore?tab=architecture" prefetch={false} className="text-xs font-medium text-[var(--color-accent-text)] hover:underline">
                      Architecture Report →
                    </Link>
                  </div>

                  {(archSummary?.highly_connected?.length ?? 0) === 0 ? (
                    <p className="text-sm text-slate-500 dark:text-slate-400">
                      Open Explore to browse the full module tree and interactive graph.
                    </p>
                  ) : (
                    <ul className="divide-y divide-slate-900/[0.06] dark:divide-slate-100/[0.07]">
                      {archSummary!.highly_connected.slice(0, 6).map((hub, idx) => {
                        const raw = String(hub.label ?? hub.id ?? '').trim();
                        if (!raw) return null;
                        const clean = raw.replace(/\(\)$/, '');
                        const callable = raw.endsWith('()') || isCallableHubLabel(raw);
                        return (
                          <li key={`${raw}-${idx}`} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                            <div className="min-w-0">
                              <div className="truncate font-mono text-[13px] font-semibold text-slate-900 dark:text-slate-100">
                                {raw}
                              </div>
                              <div className="text-xs text-slate-500 dark:text-slate-400">
                                {callable ? 'Callable symbol' : raw.includes('.') ? 'Module / file' : 'Class / type'} · {String(hub.degree ?? '?')} connections
                              </div>
                            </div>
                            <div className="flex items-center gap-2 text-xs">
                              <Link
                                href={`/explore?tab=queries&op=explain&name=${encodeURIComponent(clean)}`}
                                prefetch={false}
                                className="ri-btn-ghost !py-1 !text-xs"
                              >
                                <Compass size={13} aria-hidden /> Explain
                              </Link>
                              <Link
                                href={`/ask?q=${encodeURIComponent(callable ? `Which functions call ${clean}?` : `Where is ${clean} defined?`)}`}
                                prefetch={false}
                                className="ri-btn-ghost !py-1 !text-xs text-[var(--color-accent-text)]"
                              >
                                Ask →
                              </Link>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  )}

                  {/* Subtle journey links (not duplicated giant cards!) */}
                  <div className="flex flex-wrap gap-x-4 gap-y-1.5 border-t border-slate-900/[0.06] pt-3 text-xs font-medium text-slate-600 dark:border-slate-100/[0.07] dark:text-slate-300">
                    <Link href="/wiki" prefetch={false} className="hover:text-[var(--color-accent-text)] hover:underline">Repository Wiki</Link>
                    <Link href="/timeline" prefetch={false} className="hover:text-[var(--color-accent-text)] hover:underline">Timeline History</Link>
                    <Link href="/research" prefetch={false} className="hover:text-[var(--color-accent-text)] hover:underline">Research Lab</Link>
                    <Link href="/academy" prefetch={false} className="hover:text-[var(--color-accent-text)] hover:underline">RI Academy</Link>
                  </div>
                </section>

                <QuickFileBrowser projectId={selected.id} indexed={selected.indexed} />
              </div>

              {/* Compact 1-line optional walkthrough strip */}
              <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-slate-500 dark:text-slate-400">
                <span className="inline-flex items-center gap-2">
                  <CheckCircle2 size={13} className="text-emerald-600 dark:text-emerald-400" aria-hidden />
                  <span>Repository indexed</span>
                  <Circle size={4} className="fill-current" aria-hidden />
                  <span>New to RI? Explore guided exercises tied to {selected.name}.</span>
                </span>
                <Link href="/academy" prefetch={false} className="font-medium text-[var(--color-accent-text)] hover:underline">
                  Open RI Academy →
                </Link>
              </div>
            </>
          ) : !selected.indexed && !activeOperation ? (
            <div className="ri-surface p-8 text-center space-y-3">
              <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">Ready to index {selected.name}</h2>
              <p className="mx-auto max-w-md text-sm text-slate-600 dark:text-slate-300">
                Click <strong>Index repository</strong> above to extract structure, build the offline code graph, and populate the temporal evidence ledger.
              </p>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

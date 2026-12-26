'use client';

import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  FlaskConical,
  Info,
  Play,
  RotateCcw,
  ShieldCheck,
} from 'lucide-react';
import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import {
  ACADEMY_MODULES,
  countAcademyProgress,
  markModuleComplete,
  replayFirstRun,
  resetAcademyOnly,
  skipFirstRun,
  useAcademyState,
  type AcademyModuleId,
} from '@/lib/onboarding/academyState';
import {
  fetchAnswerCapabilities,
  fetchGraphifyArchitecture,
  fetchProjects,
  fetchStatus,
} from '@/lib/api/client';
import { readBrowserProjectId } from '@/lib/api/projectScope';
import type {
  AnswerCapabilitiesDto,
  ArchitectureDto,
  ProjectDto,
  StatusResponseDto,
} from '@/lib/api/types';

interface PracticeCheck {
  prompt: string;
  options: Array<{ label: string; correct: boolean; feedback: string }>;
}

function buildModuleExercise(
  id: AcademyModuleId,
  topHub: string | null,
  projectName: string | null,
  nodeCount: number | null,
  assertionCount: number | null,
): PracticeCheck {
  const repo = projectName ?? 'your repository';
  const hub = topHub ?? 'a hub symbol';
  switch (id) {
    case 'workspace-import':
      return {
        prompt: `When you import ${repo}, what happens to the original folder on disk?`,
        options: [
          { label: 'RI edits files in place to add metadata', correct: false, feedback: 'No — RI never modifies your original checkout.' },
          { label: 'RI tracks an isolated managed copy and leaves original files untouched', correct: true, feedback: 'Correct! All analysis and history stay isolated inside the RI workspace.' },
        ],
      };
    case 'index-repo':
      return {
        prompt: `What does indexing ${repo}${nodeCount ? ` (${nodeCount} nodes)` : ''} establish?`,
        options: [
          { label: 'A committed snapshot anchoring queries, citations, and change diffs', correct: true, feedback: 'Correct! Every structural query, wiki page, and diff ties back to that snapshot.' },
          { label: 'An autonomous decision engine that approves code merges', correct: false, feedback: 'No — RI supports human understanding and never merges code autonomously.' },
        ],
      };
    case 'explore-graph':
      return {
        prompt: `When inspecting ${hub} in Explore, how should you confirm what it actually does?`,
        options: [
          { label: 'Trust the node label alone', correct: false, feedback: 'Labels orient you quickly, but source bytes are the real evidence.' },
          { label: 'Follow its incoming/outgoing links and open the referenced source line', correct: true, feedback: 'Correct! Graph edges point straight to exact source locations for verification.' },
        ],
      };
    case 'ask-grounded':
      return {
        prompt: `If you ask RI about a function that does not exist in ${repo}, what is the right behavior?`,
        options: [
          { label: 'Return an explicit unknown / not found refusal', correct: true, feedback: 'Correct! Honest refusals prevent fabricated explanations.' },
          { label: 'Guess its behavior from similar names', correct: false, feedback: 'No — unsupported answers must be refused rather than guessed.' },
        ],
      };
    case 'evidence-beliefs':
      return {
        prompt: `Why does RI separate assertions${assertionCount ? ` (${assertionCount} active)` : ''} from derived beliefs?`,
        options: [
          { label: 'To trace which exact evidence supports, conflicts with, or invalidates each claim', correct: true, feedback: 'Correct! Explicit support links allow targeted revalidation when one file changes.' },
          { label: 'To duplicate every source file twice in storage', correct: false, feedback: 'No — the separation tracks provenance and dependency semantics.' },
        ],
      };
    case 'changes-impact':
      return {
        prompt: `Before running a trial edit to test impact on ${repo}, where should you edit?`,
        options: [
          { label: 'Directly in your active production branch', correct: false, feedback: 'Avoid that — always use a disposable copy for practice edits.' },
          { label: 'Inside a disposable practice copy of the repository', correct: true, feedback: 'Correct! You can freely rename or revert files safely and compare diffs.' },
        ],
      };
    case 'revalidation':
      return {
        prompt: 'What does "100% avoided" on a no-op refresh actually prove?',
        options: [
          { label: 'A negative control: zero false rule re-evaluations (not end-to-end speedup)', correct: true, feedback: 'Correct! Extraction still runs; avoided count measures reasoning workload selectivity.' },
          { label: 'Total wall-clock runtime dropped to zero milliseconds', correct: false, feedback: 'No — always separate avoided rule evaluations from measured wall-clock latency.' },
        ],
      };
    case 'history-timeline':
      return {
        prompt: 'What is the difference between system time and valid time in Timeline?',
        options: [
          { label: 'System time = when RI recorded the revision; valid time = real-world applicability', correct: true, feedback: 'Correct! Unknown valid-time starts are kept blank rather than invented.' },
          { label: 'They are two names for the computer clock', correct: false, feedback: 'No — bitemporal tracking distinguishes recording history from domain validity.' },
        ],
      };
    case 'exports-integrations':
      return {
        prompt: 'Which interactive graph export works completely offline with zero external CDN requests?',
        options: [
          { label: 'Legacy raw HTML referencing unpkg', correct: false, feedback: 'No — legacy upstream HTML requires internet access for its external script.' },
          { label: 'Self-contained Offline Interactive Graph HTML or Offline Canvas 2D', correct: true, feedback: 'Correct! Both bundle all scripts locally and pass offline CSP isolation.' },
        ],
      };
  }
}

export default function AcademyWorkspace() {
  const academy = useAcademyState();
  const progress = countAcademyProgress(academy);
  const [projects, setProjects] = useState<ProjectDto[]>([]);
  const [activeId, setActiveId] = useState<string | undefined>(undefined);
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [arch, setArch] = useState<ArchitectureDto | null>(null);
  const [answerCaps, setAnswerCaps] = useState<AnswerCapabilitiesDto | null>(null);
  const [resetNotice, setResetNotice] = useState<string | null>(null);
  const [stageFilter, setStageFilter] = useState<string>('All');
  const [openExercise, setOpenExercise] = useState<AcademyModuleId | null>(null);
  const [answers, setAnswers] = useState<Partial<Record<AcademyModuleId, number>>>({});

  useEffect(() => {
    const pid = readBrowserProjectId();
    const ctrl = new AbortController();
    fetchProjects(ctrl.signal)
      .then((res) => {
        setProjects(res.projects);
        setActiveId(pid);
      })
      .catch(() => setProjects([]));
    if (pid) {
      fetchStatus({ bypassCache: true })
        .then(setStatus)
        .catch(() => setStatus(null));
      fetchGraphifyArchitecture(null, { bypassCache: true })
        .then(setArch)
        .catch(() => setArch(null));
      fetchAnswerCapabilities(pid, ctrl.signal)
        .then(setAnswerCaps)
        .catch(() => setAnswerCaps(null));
    }
    return () => ctrl.abort();
  }, []);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeId) ?? null,
    [projects, activeId],
  );
  const topHubMeta = useMemo(() => {
    const h = arch?.highly_connected?.[0];
    const raw = String(h?.label ?? h?.id ?? '').trim();
    const name = raw.replace(/\(\)$/, '');
    if (!name) return null;
    const callable = raw.endsWith('()');
    return { name, display: callable ? `${name}()` : name, callable };
  }, [arch]);
  const topHub = topHubMeta?.name ?? null;

  const hasProject = projects.length > 0;
  const hasIndexed = projects.some((p) => p.indexed);
  const stages = ['All', 'Understand', 'Explore', 'Investigate', 'Review changes', 'Explain', 'Integrate'];
  const visibleModules = stageFilter === 'All'
    ? ACADEMY_MODULES
    : ACADEMY_MODULES.filter((m) => m.stage === stageFilter);
  const nextModule = ACADEMY_MODULES.find((m) => !academy.completed[m.id]) ?? null;

  function contextualHref(modId: AcademyModuleId, fallback: string): string {
    if (modId === 'ask-grounded' && topHubMeta) {
      const prompt = topHubMeta.callable
        ? `Which functions call ${topHubMeta.name}?`
        : `Where is ${topHubMeta.name} defined?`;
      return `/ask?q=${encodeURIComponent(prompt)}`;
    }
    if (modId === 'explore-graph' && topHubMeta) {
      return `/explore?tab=queries&op=explain&name=${encodeURIComponent(topHubMeta.name)}`;
    }
    return fallback;
  }

  function liveStatusFor(id: AcademyModuleId): string | null {
    if (id === 'workspace-import') {
      return activeProject
        ? `Connected: ${activeProject.name} (${projects.length} saved)`
        : hasProject
          ? `${projects.length} saved ${projects.length === 1 ? 'repository' : 'repositories'} — select one in the top bar`
          : 'No repository imported yet — start on Overview';
    }
    if (id === 'index-repo') {
      return arch
        ? `Snapshot #${arch.snapshot.snapshot_sequence}: ${arch.nodes} nodes · ${arch.edges} edges · ${arch.communities.length} communities`
        : hasIndexed
          ? 'At least one repository is indexed'
          : 'Index a repository to unlock graphs and exercises';
    }
    if (id === 'explore-graph' && topHubMeta) {
      return `Practice target from this repo: ${topHubMeta.display}`;
    }
    if (id === 'ask-grounded' && answerCaps) {
      return answerCaps.ollama_available
        ? `Deterministic graph + Local AI (${answerCaps.model ?? 'ready'})`
        : 'Deterministic graph answers ready (offline)';
    }
    if (id === 'evidence-beliefs' && status && status.status !== 'UNINITIALIZED') {
      return `Live snapshot: ${status.total_assertions} assertions · ${status.total_beliefs} current beliefs (base + derived)`;
    }
    return null;
  }

  function handleReset() {
    resetAcademyOnly();
    setAnswers({});
    setOpenExercise(null);
    setResetNotice('Tutorial progress cleared. Your repositories, snapshots, beliefs, history, and Work Memory were not touched.');
  }

  return (
    <div className="space-y-5">
      {/* Progress & Context Header */}
      <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-0.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Hands-on walkthrough{activeProject ? ` · ${activeProject.name}` : ''}
              </h2>
              <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium tabular-nums text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                {progress.done}/{progress.total} reviewed · {progress.verifiedByAction} verified in app · Progress is shared across repositories in this browser
              </span>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-300">
              Guided, project-aware exercises with immediate feedback. Progress stays local to this browser and never grades or modifies your project.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {nextModule && (
              <Link
                href={contextualHref(nextModule.id, nextModule.href)}
                prefetch={false}
                className="inline-flex items-center gap-1.5 rounded-md bg-blue-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-800 dark:bg-blue-600 dark:hover:bg-blue-500"
              >
                Continue: {nextModule.order}. {nextModule.actionLabel.replace(/^(Go to |Open )/, '')} <ArrowRight size={13} aria-hidden />
              </Link>
            )}
            {academy.firstRunDismissed ? (
              <button
                type="button"
                onClick={replayFirstRun}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                <RotateCcw size={12} aria-hidden /> Show Overview guide
              </button>
            ) : (
              <button
                type="button"
                onClick={skipFirstRun}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Hide Overview guide
              </button>
            )}
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
            >
              Reset progress
            </button>
          </div>
        </div>

        <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800" aria-hidden>
          <div
            className="h-full rounded-full bg-blue-700 transition-all dark:bg-blue-500"
            style={{ width: `${Math.round((progress.done / progress.total) * 100)}%` }}
          />
        </div>

        {resetNotice && (
          <div role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
            {resetNotice}
          </div>
        )}
      </section>

      {/* Safe End-to-End Change & Review Practice Sequence */}
      <section className="rounded-lg border border-blue-200 bg-blue-50/50 p-4 space-y-3 dark:border-blue-900/70 dark:bg-blue-950/25">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <FlaskConical size={16} className="text-blue-700 dark:text-blue-400" aria-hidden />
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              Guided Change-to-Explanation Walkthrough
            </h2>
          </div>
          <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-800 dark:text-emerald-300">
            <ShieldCheck size={13} aria-hidden /> Read-only walkthrough — copy folder manually before editing
          </span>
        </div>
        <p className="text-xs text-slate-700 dark:text-slate-300">
          RI does not clone repositories for you. To try an edit safely, duplicate your repo folder first, import the copy on Overview, and follow these 5 steps to observe targeted revalidation vs. full evaluation.
        </p>
        <ol className="grid gap-2 text-xs sm:grid-cols-5">
          {[
            { n: 1, title: 'Edit copy', desc: topHubMeta ? (topHubMeta.callable ? `Rename or edit a caller of ${topHubMeta.display}` : `Inspect or edit a reference to ${topHubMeta.display}`) : 'Make a small function edit in a copied repo', href: '/changes' },
            { n: 2, title: 'Preview impact', desc: 'Scan diffs & check affected nodes without committing', href: '/changes' },
            { n: 3, title: 'Revalidate', desc: 'Refresh index or preview knowledge changes', href: '/revalidate' },
            { n: 4, title: 'Compare', desc: 'Check targeted vs. full rule evaluations & parity', href: '/research' },
            { n: 5, title: 'Explain', desc: 'Inspect before/after snapshots in Timeline & Knowledge', href: '/timeline' },
          ].map((step) => (
            <li key={step.n}>
              <Link
                href={step.href}
                prefetch={false}
                className="flex h-full flex-col justify-between rounded-md border border-blue-200/80 bg-white p-2.5 hover:border-blue-400 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-blue-700"
              >
                <div>
                  <span className="font-semibold text-blue-800 dark:text-blue-300">{step.n}. {step.title}</span>
                  <p className="mt-1 text-[11px] leading-snug text-slate-600 dark:text-slate-300">{step.desc}</p>
                </div>
                <span className="mt-2 inline-flex items-center gap-1 text-[11px] font-medium text-blue-700 dark:text-blue-300">
                  Open step <ArrowRight size={11} aria-hidden />
                </span>
              </Link>
            </li>
          ))}
        </ol>
      </section>

      {/* Stage Filter */}
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter modules by workflow stage">
        {stages.map((stage) => {
          const active = stageFilter === stage;
          return (
            <button
              key={stage}
              type="button"
              aria-pressed={active}
              onClick={() => setStageFilter(stage)}
              className={
                active
                  ? 'rounded-full bg-slate-900 px-3 py-1 text-xs font-semibold text-white dark:bg-slate-100 dark:text-slate-900'
                  : 'rounded-full bg-[var(--color-surface-subtle)] px-3 py-1 text-xs font-medium text-slate-700 hover:bg-[var(--color-surface-hover)] dark:text-slate-200'
              }
            >
              {stage}
            </button>
          );
        })}
      </div>

      {/* Modules Grid with Interactive Practice Checks */}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {visibleModules.map((mod) => {
          const entry = academy.completed[mod.id];
          const liveNote = liveStatusFor(mod.id);
          const exercise = buildModuleExercise(
            mod.id,
            topHub,
            activeProject?.name ?? null,
            arch?.nodes ?? null,
            status?.total_assertions ?? null,
          );
          const pickedIdx = answers[mod.id];
          const pickedOption = pickedIdx !== undefined ? exercise.options[pickedIdx] : null;
          const showingQuiz = openExercise === mod.id;

          return (
            <article
              key={mod.id}
              className="flex flex-col justify-between rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900"
            >
              <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                    {mod.order}. {mod.stage}
                  </span>
                  {entry ? (
                    <span
                      className={
                        entry.via === 'action'
                          ? 'inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300'
                          : 'inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-800 dark:border-blue-900 dark:bg-blue-950/50 dark:text-blue-300'
                      }
                    >
                      <CheckCircle2 size={12} aria-hidden />
                      {entry.via === 'action' ? 'Verified in app' : 'Reviewed'}
                    </span>
                  ) : (
                    <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                      Try exercise
                    </span>
                  )}
                </div>

                <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {mod.title}
                </h3>
                <p className="text-xs leading-relaxed text-slate-700 dark:text-slate-300">
                  {mod.summary}
                </p>

                <div className="rounded-md border border-slate-200 bg-slate-50 p-2.5 text-xs text-slate-700 space-y-1 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300">
                  {liveNote && (
                    <p className="font-medium text-blue-800 dark:text-blue-300">
                      {liveNote}
                    </p>
                  )}
                  <p className="flex items-start gap-1.5 text-slate-600 dark:text-slate-300">
                    <Info size={13} className="mt-0.5 shrink-0 text-slate-500" aria-hidden />
                    <span>{mod.illustrativeExample}</span>
                  </p>
                </div>

                {showingQuiz && (
                  <div className="rounded-md border border-blue-200 bg-blue-50/50 p-3 space-y-2 text-xs dark:border-blue-900/70 dark:bg-blue-950/30">
                    <p className="font-semibold text-slate-900 dark:text-slate-100">{exercise.prompt}</p>
                    <div className="space-y-1.5">
                      {exercise.options.map((opt, idx) => (
                        <button
                          key={opt.label}
                          type="button"
                          onClick={() => {
                            setAnswers((prev) => ({ ...prev, [mod.id]: idx }));
                            if (opt.correct) markModuleComplete(mod.id, 'guide');
                          }}
                          className={
                            pickedIdx === idx
                              ? opt.correct
                                ? 'w-full rounded border border-emerald-500 bg-emerald-50 px-2.5 py-1.5 text-left font-medium text-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-200'
                                : 'w-full rounded border border-amber-500 bg-amber-50 px-2.5 py-1.5 text-left font-medium text-amber-900 dark:bg-amber-950/50 dark:text-amber-200'
                              : 'w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-left text-slate-800 hover:border-blue-400 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200'
                          }
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                    {pickedOption && (
                      <p role="status" className={pickedOption.correct ? 'text-emerald-800 dark:text-emerald-300' : 'text-amber-800 dark:text-amber-300'}>
                        {pickedOption.feedback}
                      </p>
                    )}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-900/[0.06] pt-3 dark:border-slate-100/[0.07]">
                <Link
                  href={contextualHref(mod.id, mod.href)}
                  prefetch={false}
                  className="ri-btn-secondary !py-1.5 !px-3 !text-xs"
                >
                  {mod.actionLabel} <ArrowRight size={13} aria-hidden />
                </Link>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    aria-expanded={showingQuiz}
                    onClick={() => setOpenExercise(showingQuiz ? null : mod.id)}
                    className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-xs font-medium text-blue-800 hover:bg-blue-100 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-200"
                  >
                    <Play size={11} aria-hidden /> {showingQuiz ? 'Hide check' : 'Quick check'}
                  </button>
                  {!entry && (
                    <button
                      type="button"
                      onClick={() => markModuleComplete(mod.id, 'guide')}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-2 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200"
                    >
                      <BookOpen size={12} aria-hidden /> Mark reviewed
                    </button>
                  )}
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}

'use client';

import { CheckCircle2, Circle, Compass, GraduationCap, RotateCcw, X } from 'lucide-react';
import Link from 'next/link';
import {
  countAcademyProgress,
  resumeFirstRun,
  skipFirstRun,
  useAcademyState,
  type AcademyModuleId,
} from '@/lib/onboarding/academyState';

interface Props {
  hasProject: boolean;
  isIndexed: boolean;
  onOpenImport?: () => void;
}

interface JourneyStep {
  id: string;
  label: string;
  hint: string;
  href: string;
  done: boolean;
  modules: AcademyModuleId[];
}

export default function GuidedFirstRunBanner({ hasProject, isIndexed, onOpenImport }: Props) {
  const academy = useAcademyState();
  const progress = countAcademyProgress(academy);

  const steps: JourneyStep[] = [
    {
      id: 'add',
      label: '1. Add repo',
      hint: 'Open an authorized local folder',
      href: '/',
      done: hasProject,
      modules: ['workspace-import'],
    },
    {
      id: 'index',
      label: '2. Index',
      hint: 'Build graph and belief snapshot',
      href: '/',
      done: isIndexed,
      modules: ['index-repo'],
    },
    {
      id: 'explore',
      label: '3. Explore',
      hint: 'Navigate graph and source lines',
      href: '/explore',
      done: Boolean(academy.completed['explore-graph']),
      modules: ['explore-graph'],
    },
    {
      id: 'investigate',
      label: '4. Investigate',
      hint: 'Ask RI and inspect Knowledge DAG',
      href: '/ask',
      done: Boolean(academy.completed['ask-grounded'] || academy.completed['evidence-beliefs']),
      modules: ['ask-grounded', 'evidence-beliefs'],
    },
    {
      id: 'changes',
      label: '5. Review changes',
      hint: 'Check impact and revalidation',
      href: '/changes',
      done: Boolean(academy.completed['changes-impact'] || academy.completed['revalidation']),
      modules: ['changes-impact', 'revalidation'],
    },
  ];

  const completedSteps = steps.filter((s) => s.done).length;

  if (academy.firstRunDismissed) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        <span className="inline-flex items-center gap-1.5">
          <GraduationCap size={14} className="text-blue-700 dark:text-blue-400" aria-hidden />
          Getting started guide hidden ({progress.done}/{progress.total} modules completed). Everything works normally without it.
        </span>
        <div className="flex flex-wrap items-center gap-3 font-medium">
          <button
            type="button"
            onClick={resumeFirstRun}
            className="inline-flex items-center gap-1 text-blue-700 hover:underline dark:text-blue-300"
          >
            <RotateCcw size={12} aria-hidden /> Resume guide
          </button>
          <Link href="/academy" prefetch={false} className="text-blue-700 hover:underline dark:text-blue-300">
            Open RI Academy
          </Link>
        </div>
      </div>
    );
  }

  return (
    <section
      aria-label="Getting started guide"
      className="rounded-lg border border-blue-200 bg-blue-50/60 p-4 dark:border-blue-900/70 dark:bg-blue-950/30"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-0.5">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
            <Compass size={16} className="text-blue-700 dark:text-blue-400" aria-hidden />
            Start here: 5 steps from code to verified explanation
          </h2>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Optional walkthrough · <span className="tabular-nums font-medium">{completedSteps}/5</span> steps complete. You can skip this guide anytime and use RI directly.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/academy"
            prefetch={false}
            className="inline-flex items-center gap-1.5 rounded-md border border-blue-300 bg-white px-2.5 py-1.5 text-xs font-medium text-blue-800 hover:bg-blue-50 dark:border-blue-800 dark:bg-slate-900 dark:text-blue-200 dark:hover:bg-slate-800"
          >
            <GraduationCap size={14} aria-hidden />
            RI Academy ({progress.done}/{progress.total})
          </Link>
          <button
            type="button"
            onClick={skipFirstRun}
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <X size={13} aria-hidden /> Skip guide
          </button>
        </div>
      </div>

      <ol className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {steps.map((step) => {
          const cardContent = (
            <>
              <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-900 dark:text-slate-100">
                {step.done ? (
                  <CheckCircle2 size={14} className="shrink-0 text-emerald-700 dark:text-emerald-400" aria-hidden />
                ) : (
                  <Circle size={14} className="shrink-0 text-slate-400 dark:text-slate-500" aria-hidden />
                )}
                {step.label}
              </span>
              <span className="mt-1 block text-xs text-slate-600 dark:text-slate-300">{step.hint}</span>
            </>
          );

          if (step.id === 'add' && !hasProject && onOpenImport) {
            return (
              <li key={step.id}>
                <button
                  type="button"
                  onClick={onOpenImport}
                  className="h-full w-full rounded-md border border-blue-200 bg-white px-3 py-2 text-left transition-colors hover:border-blue-400 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-blue-700"
                >
                  {cardContent}
                </button>
              </li>
            );
          }

          return (
            <li key={step.id}>
              <Link
                href={step.href}
                prefetch={false}
                className={
                  step.done
                    ? 'block h-full rounded-md border border-emerald-200 bg-emerald-50/70 px-3 py-2 transition-colors hover:border-emerald-400 dark:border-emerald-900/70 dark:bg-emerald-950/30'
                    : 'block h-full rounded-md border border-slate-200 bg-white px-3 py-2 transition-colors hover:border-blue-400 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-blue-700'
                }
              >
                {cardContent}
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

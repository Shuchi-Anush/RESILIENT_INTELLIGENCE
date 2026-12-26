'use client';

import { useSyncExternalStore } from 'react';

export type AcademyModuleId =
  | 'workspace-import'
  | 'index-repo'
  | 'explore-graph'
  | 'ask-grounded'
  | 'evidence-beliefs'
  | 'changes-impact'
  | 'revalidation'
  | 'history-timeline'
  | 'exports-integrations';

export type CompletionSource = 'action' | 'guide';

export interface AcademyState {
  version: 1;
  firstRunDismissed: boolean;
  hintsVisible: boolean;
  completed: Partial<Record<AcademyModuleId, { via: CompletionSource; at: string }>>;
  lastUpdated: string | null;
}

export const ACADEMY_STORAGE_KEY = 'ri-academy-v1';

const DEFAULT_STATE: AcademyState = {
  version: 1,
  firstRunDismissed: false,
  hintsVisible: true,
  completed: {},
  lastUpdated: null,
};

export interface AcademyModuleMeta {
  id: AcademyModuleId;
  order: number;
  stage: 'Understand' | 'Explore' | 'Investigate' | 'Review changes' | 'Explain' | 'Integrate';
  title: string;
  summary: string;
  whyItMatters: string;
  actionLabel: string;
  href: string;
  illustrativeExample: string;
  practiceNote: string;
}

export const ACADEMY_MODULES: readonly AcademyModuleMeta[] = [
  {
    id: 'workspace-import',
    order: 1,
    stage: 'Understand',
    title: 'Create a Workspace & Import a Repository',
    summary: 'Open an authorized local repository folder so RI can track a managed, isolated copy.',
    whyItMatters: 'RI never edits your original checkout. All analysis and temporal records belong to that project snapshot.',
    actionLabel: 'Go to Overview',
    href: '/',
    illustrativeExample: 'Illustrative example: Importing a 28-file Python service creates its own saved workspace entry without modifying the source folder on disk.',
    practiceNote: 'Use a disposable copy of a small repository when experimenting with edits.',
  },
  {
    id: 'index-repo',
    order: 2,
    stage: 'Understand',
    title: 'Index & Read the Architecture Overview',
    summary: 'Run indexing to extract code symbols, communities, assertions, and initial beliefs.',
    whyItMatters: 'An indexed snapshot anchors every structural query, citation, and future change comparison.',
    actionLabel: 'Open Overview',
    href: '/',
    illustrativeExample: 'Illustrative example: After indexing, the summary shows node/edge counts, communities, assertions, and key hub symbols to inspect first.',
    practiceNote: 'Watch the step indicator progress from copying source to snapshot committed.',
  },
  {
    id: 'explore-graph',
    order: 3,
    stage: 'Explore',
    title: 'Explore Code Relationships & Source Files',
    summary: 'Inspect the interactive offline code graph, file tree, call flow, and jump straight to exact source lines.',
    whyItMatters: 'Graph navigation helps you orient rapidly; opening source verifies what the code actually does.',
    actionLabel: 'Open Explore',
    href: '/explore',
    illustrativeExample: 'Illustrative example: Selecting a hub symbol highlights its callers and callees and opens the exact file and line in the source viewer.',
    practiceNote: 'Switch between Native Interactive Graph and Canvas 2D for large codebases; both run offline.',
  },
  {
    id: 'ask-grounded',
    order: 4,
    stage: 'Investigate',
    title: 'Ask Grounded Questions',
    summary: 'Query symbols, callers, definitions, and impact with verified source citations and honest refusals.',
    whyItMatters: 'When evidence is missing or ambiguous, RI refuses to guess instead of fabricating an answer.',
    actionLabel: 'Open Ask RI',
    href: '/ask',
    illustrativeExample: 'Illustrative example: Asking about an unknown class returns an explicit "not found" outcome instead of an invented explanation.',
    practiceNote: 'Deterministic graph answers work offline; optional local Ollama only summarizes verified evidence.',
  },
  {
    id: 'evidence-beliefs',
    order: 5,
    stage: 'Investigate',
    title: 'Inspect Evidence, Assertions & Beliefs',
    summary: 'Trace how source-scoped evidence assertions support base and derived beliefs in the Knowledge DAG.',
    whyItMatters: 'Separating raw extraction assertions from derived beliefs makes provenance auditable and disagreements explicit.',
    actionLabel: 'Open Knowledge',
    href: '/knowledge',
    illustrativeExample: 'Illustrative example: Hexagon nodes represent source assertions (e.g., function A calls B at L12); rounded rectangular nodes represent beliefs supported by them.',
    practiceNote: 'Use "Expand parents" or "Expand dependents" one hop at a time to keep large graphs readable.',
  },
  {
    id: 'changes-impact',
    order: 6,
    stage: 'Review changes',
    title: 'Dependency-Aware Impact Review',
    summary: 'Scan edits in the original checkout to preview added, modified, and removed files plus affected symbols.',
    whyItMatters: 'Reviewing impact before refreshing highlights which parts of the codebase actually depend on your edit.',
    actionLabel: 'Open Changes',
    href: '/changes',
    illustrativeExample: 'Illustrative example: Adding a comment produces zero affected structural beliefs; renaming a shared helper flags its direct callers.',
    practiceNote: 'Make trial edits only in a disposable practice copy — never your active production branch.',
  },
  {
    id: 'revalidation',
    order: 7,
    stage: 'Review changes',
    title: 'Targeted Revalidation & Research Comparator',
    summary: 'Refresh the snapshot and compare targeted dependency revalidation against exhaustive full evaluation.',
    whyItMatters: 'RI measures how many belief evaluations were avoided while verifying exact parity with full recomputation.',
    actionLabel: 'Open Research',
    href: '/research',
    illustrativeExample: 'Illustrative example: In a local benchmark, editing an unrelated file avoided all eligible rule re-evaluations while matching full evaluation results.',
    practiceNote: 'Avoided rule evaluations measure reasoning workload reduction, not end-to-end wall-clock speedup.',
  },
  {
    id: 'history-timeline',
    order: 8,
    stage: 'Explain',
    title: 'Temporal History & Human Explanations',
    summary: 'Query belief states across system-recording time and validity intervals to explain what changed and why.',
    whyItMatters: 'Auditors and reviewers need to inspect prior belief states, not just the latest snapshot.',
    actionLabel: 'Open Timeline',
    href: '/timeline',
    illustrativeExample: 'Illustrative example: Querying an earlier timestamp reconstructs the belief table as it existed before a function rename was committed.',
    practiceNote: 'Open any belief node in Knowledge to inspect its supporting citations and prior versions.',
  },
  {
    id: 'exports-integrations',
    order: 9,
    stage: 'Integrate',
    title: 'Exports, Local AI & Agent Integrations',
    summary: 'Download offline HTML/GraphML/Wiki bundles and inspect verified local AI and MCP setup instructions.',
    whyItMatters: 'Share reproducible artifacts offline without external CDNs, and connect compatible tools safely over local STDIO.',
    actionLabel: 'Open Exports',
    href: '/exports',
    illustrativeExample: 'Illustrative example: Downloading the Offline Interactive Graph produces a self-contained HTML file with zero external network calls.',
    practiceNote: 'Optional integrations display verified commands and prerequisites; nothing installs automatically.',
  },
];

const listeners = new Set<() => void>();
let cachedRaw: string | null = null;
let cachedParsed: AcademyState = DEFAULT_STATE;

function safeParse(raw: string | null): AcademyState {
  if (!raw) return DEFAULT_STATE;
  try {
    const parsed = JSON.parse(raw) as Partial<AcademyState>;
    if (!parsed || parsed.version !== 1 || typeof parsed !== 'object') return DEFAULT_STATE;
    const completed: AcademyState['completed'] = {};
    if (parsed.completed && typeof parsed.completed === 'object') {
      const validIds = new Set<string>(ACADEMY_MODULES.map((m) => m.id));
      for (const [k, v] of Object.entries(parsed.completed)) {
        if (
          validIds.has(k) &&
          v &&
          typeof v === 'object' &&
          (v.via === 'action' || v.via === 'guide') &&
          typeof v.at === 'string'
        ) {
          completed[k as AcademyModuleId] = { via: v.via, at: v.at };
        }
      }
    }
    return {
      version: 1,
      firstRunDismissed: Boolean(parsed.firstRunDismissed),
      hintsVisible: parsed.hintsVisible !== false,
      completed,
      lastUpdated: typeof parsed.lastUpdated === 'string' ? parsed.lastUpdated : null,
    };
  } catch {
    return DEFAULT_STATE;
  }
}

export function readAcademyState(): AcademyState {
  if (typeof window === 'undefined') return DEFAULT_STATE;
  try {
    const raw = window.localStorage.getItem(ACADEMY_STORAGE_KEY);
    if (raw === cachedRaw) return cachedParsed;
    cachedRaw = raw;
    cachedParsed = safeParse(raw);
    return cachedParsed;
  } catch {
    return DEFAULT_STATE;
  }
}

function writeAcademyState(next: AcademyState): void {
  if (typeof window === 'undefined') return;
  try {
    const serialized = JSON.stringify(next);
    window.localStorage.setItem(ACADEMY_STORAGE_KEY, serialized);
    cachedRaw = serialized;
    cachedParsed = next;
  } catch {
    cachedParsed = next;
  }
  listeners.forEach((cb) => cb());
}

function subscribe(callback: () => void): () => void {
  listeners.add(callback);
  const onStorage = (ev: StorageEvent) => {
    if (ev.key === ACADEMY_STORAGE_KEY || ev.key === null) {
      cachedRaw = null;
      callback();
    }
  };
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(callback);
    window.removeEventListener('storage', onStorage);
  };
}

export function useAcademyState(): AcademyState {
  return useSyncExternalStore(subscribe, readAcademyState, () => DEFAULT_STATE);
}

export function markModuleComplete(id: AcademyModuleId, via: CompletionSource): void {
  const cur = readAcademyState();
  const existing = cur.completed[id];
  // Never downgrade an action-verified completion to guide-reviewed.
  if (existing?.via === 'action' && via === 'guide') return;
  if (existing?.via === via) return;
  writeAcademyState({
    ...cur,
    completed: {
      ...cur.completed,
      [id]: { via, at: new Date().toISOString() },
    },
    lastUpdated: new Date().toISOString(),
  });
}

export function skipFirstRun(): void {
  const cur = readAcademyState();
  writeAcademyState({
    ...cur,
    firstRunDismissed: true,
    lastUpdated: new Date().toISOString(),
  });
}

export function resumeFirstRun(): void {
  const cur = readAcademyState();
  writeAcademyState({
    ...cur,
    firstRunDismissed: false,
    hintsVisible: true,
    lastUpdated: new Date().toISOString(),
  });
}

export function replayFirstRun(): void {
  const cur = readAcademyState();
  writeAcademyState({
    ...cur,
    firstRunDismissed: false,
    hintsVisible: true,
    lastUpdated: new Date().toISOString(),
  });
}

export function resetAcademyOnly(): void {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(ACADEMY_STORAGE_KEY);
    } catch {
      // ignore storage errors
    }
  }
  cachedRaw = null;
  cachedParsed = DEFAULT_STATE;
  listeners.forEach((cb) => cb());
}

export function countAcademyProgress(state: AcademyState): {
  total: number;
  done: number;
  verifiedByAction: number;
} {
  let done = 0;
  let verifiedByAction = 0;
  for (const mod of ACADEMY_MODULES) {
    const entry = state.completed[mod.id];
    if (entry) {
      done += 1;
      if (entry.via === 'action') verifiedByAction += 1;
    }
  }
  return { total: ACADEMY_MODULES.length, done, verifiedByAction };
}

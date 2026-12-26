/** Deterministic helpers for readable code/evidence formatting without inventing data. */

export interface ReadableEvidenceSummary {
  readableTitle: string;
  readablePredicate: string;
  shortSubject: string;
  shortObject: string;
}

const PREDICATE_LABELS: Record<string, string> = {
  exists: 'defined in',
  contains: 'contains member',
  imports: 'imports symbol',
  imports_from: 'imports module',
  calls: 'calls',
  uses: 'references',
  method: 'defines method',
  inherits: 'inherits from',
  implements: 'implements',
  reads_from: 'reads from',
  references: 'references',
  calls_tool: 'invokes tool',
  documents: 'documents',
  tests: 'tests',
};

export function shortSymbol(rawId: string): string {
  if (!rawId) return '';
  const stripped = rawId.replace(/^(component|derived|concept|evidence):/, '');
  const withoutSource = stripped.split('@')[0] ?? stripped;
  const decoded = (() => {
    try {
      return decodeURIComponent(withoutSource);
    } catch {
      return withoutSource;
    }
  })();
  return decoded;
}

/** Decode percent-encoded paths (e.g. api%2Fserver.py -> api/server.py) for human-facing text. */
export function decodeReadableText(raw: string | null | undefined): string {
  if (!raw) return '';
  return raw.replace(/[A-Za-z0-9_.:-]+(?:%2[Ff][A-Za-z0-9_.:-]+)+/g, (seg) => {
    try {
      return decodeURIComponent(seg);
    } catch {
      return seg;
    }
  });
}

/** Turn raw ledger belief/component descriptions into calm, plain-English prose without %2F or redundant IDs. */
export function humanizeBeliefText(description: string | null | undefined, fallbackId?: string): string {
  const clean = decodeReadableText(description ?? '').trim();
  if (!clean) return shortSymbol(fallbackId ?? '');
  const anchored = /^(.+?)[,;:\s]+anchored by\s+'[^']+'(?:.*)$/i.exec(clean);
  if (anchored && anchored[1]) {
    const trimmed = anchored[1].replace(/[,;:\s]+$/, '').trim();
    return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
  }
  const existsMatch = /^Component\s+'([^']+)'\s+exists in\s+(.+)$/i.exec(clean);
  if (existsMatch) return `${existsMatch[1]} exists in ${existsMatch[2]}`;
  return clean;
}

export function formatReadableEvidence(input: {
  label?: string;
  subject_id?: string;
  predicate?: string;
  object_label?: string;
  object_id?: string;
  source_file?: string;
}): ReadableEvidenceSummary {
  const shortSubject = input.label?.trim() || shortSymbol(input.subject_id ?? '');
  const shortObject = input.object_label?.trim() || shortSymbol(input.object_id ?? '');
  const pred = (input.predicate ?? '').trim();
  const readablePredicate = PREDICATE_LABELS[pred] ?? (pred ? pred.replace(/_/g, ' ') : 'relates to');

  let readableTitle = shortSubject;
  if (pred === 'exists' && input.source_file) {
    readableTitle = `${shortSubject} (${input.source_file})`;
  } else if (shortObject) {
    readableTitle = `${shortSubject} ${readablePredicate} ${shortObject}`;
  }

  return {
    readableTitle,
    readablePredicate,
    shortSubject,
    shortObject,
  };
}

export interface DerivedRuleSummary {
  title: string;
  semantics: string;
}

/** Human-readable explanation of deterministic RI derivation rule semantics (uncalibrated). */
export function describeDerivedRule(
  ruleId?: string | null,
  params?: Record<string, unknown> | null,
): DerivedRuleSummary {
  const minOutbound = typeof params?.min_outbound === 'number' ? params.min_outbound : null;
  switch (ruleId) {
    case 'DIRECT_EXACT':
      return {
        title: 'Direct Exact Evidence Rule',
        semantics: 'Holds when its single bound canonical assertion remains active in the current snapshot.',
      };
    case 'R1_MULTI_EVIDENCE_COUPLING':
      return {
        title: 'R1 Multi-Evidence Dependency Coupling',
        semantics: `Holds when the subject's existence assertion and at least ${minOutbound ?? 2} distinct dependency assertions remain active (assertions may share one source file).`,
      };
    case 'R2_ALTERNATIVE_SUPPORT':
      return {
        title: 'R2 Alternative Support (Disjunctive)',
        semantics: 'Remains supported as long as at least one declared alternative evidence assertion is active.',
      };
    case 'R3_CONJUNCTIVE_GATE':
      return {
        title: 'R3 Conjunctive Support Gate',
        semantics: 'Requires all declared supporting evidence assertions and parent beliefs to hold simultaneously.',
      };
    case 'R4_TRANSITIVE_DERIVED_CHAIN':
      return {
        title: 'R4 Transitive Derived Chain',
        semantics: 'Propagates upstream parent belief status changes and re-evaluates only affected downstream chains.',
      };
    case 'R5_DIAMOND_CONVERGENCE':
      return {
        title: 'R5 Diamond Convergence',
        semantics: 'Aggregates multiple derivation paths from shared ancestor beliefs while maintaining DAG consistency.',
      };
    case 'R6_CONFLICT_AND_ISOLATION':
      return {
        title: 'R6 Conflict & Grounding Check',
        semantics: 'Detects mutually inconsistent claims or beliefs supported solely by ungrounded/external inference.',
      };
    default:
      return {
        title: ruleId ? `Rule ${ruleId}` : 'Deterministic Structural Belief',
        semantics: 'Evaluated deterministically from active canonical assertions and parent beliefs (weights are ordinal, not probabilities).',
      };
  }
}

export function formatTemporalField(
  val: string | null | undefined,
  kind: 'start' | 'end',
): string {
  if (val === null || val === undefined || val === '') {
    return kind === 'start' ? 'Unknown start' : 'Present (open interval)';
  }
  return val;
}

export interface FormattedTimestamp {
  local: string;
  utc: string;
  tzLabel: string;
  valid: boolean;
}

/**
 * Format canonical UTC ISO timestamps consistently in the user's local timezone
 * while preserving the exact UTC string for auditability and reproducibility.
 */
export function formatTimestampLocal(val: string | null | undefined): FormattedTimestamp {
  if (!val || !val.trim()) {
    return { local: 'Not recorded', utc: '', tzLabel: '', valid: false };
  }
  const d = new Date(val);
  if (Number.isNaN(d.getTime())) {
    return { local: val, utc: val, tzLabel: '', valid: false };
  }
  const utc = d.toISOString().replace('T', ' ').replace(/\.\d+Z$/, ' UTC');
  try {
    const tzLabel =
      new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' })
        .formatToParts(d)
        .find((p) => p.type === 'timeZoneName')?.value ?? '';
    const local = new Intl.DateTimeFormat(undefined, {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: 'numeric',
      minute: '2-digit',
      second: '2-digit',
      timeZoneName: 'short',
    }).format(d);
    return { local, utc, tzLabel, valid: true };
  } catch {
    return { local: utc, utc, tzLabel: 'UTC', valid: true };
  }
}

/** Friendly RI user-facing error phrasing without losing original technical details. */
export function formatApiErrorMessage(
  status: number,
  detail: string,
  errorCode: string | null = null,
): { summary: string; technical: string } {
  const technical = `HTTP ${status}${errorCode ? ` · ${errorCode}` : ''}: ${detail}`;
  if (status === 409) {
    if (errorCode === 'project_busy') {
      return {
        summary: 'Another repository operation is currently running. Wait a moment and retry.',
        technical,
      };
    }
    if (errorCode === 'source_changed' || errorCode === 'presentation_stale' || /source.*chang|stale/i.test(detail)) {
      return {
        summary: 'Repository changed — refresh required before viewing or exporting this snapshot.',
        technical,
      };
    }
    return {
      summary: 'Repository changed — refresh required.',
      technical,
    };
  }
  if (status === 404) {
    return { summary: detail || 'Requested item was not found in the active repository.', technical };
  }
  if (status === 502 || status === 503 || status === 504) {
    return {
      summary: 'Local RI service is temporarily unavailable. Check Diagnostics or retry shortly.',
      technical,
    };
  }
  return { summary: detail || `Request failed (code ${status}).`, technical };
}

/**
 * Presentation-only RI terminology normalizer for generated reports and Wiki text.
 * Does NOT alter code identifiers, file paths, citations, API routes, or legal notices.
 */
export function formatRiTerm(text: string): string {
  if (!text) return '';
  return text
    .replace(/\bGod Nodes\b/g, 'Architectural Hubs')
    .replace(/\bGod Node\b/g, 'Architectural Hub')
    .replace(/\bgod nodes\b/g, 'architectural hubs')
    .replace(/\bGraphify Code Graph\b/g, 'Code Graph')
    .replace(/\bGraphify Output\b/g, 'Architecture Report')
    .replace(/\bNative Graphify MCP Server\b/g, 'RI Agent Interface')
    .replace(/\bSaved Graphify work memory\b/gi, 'Saved Work Memory')
    .replace(/\bGraphify Work Memory\b/g, 'Work Memory')
    .replace(/\bGraphify Presentation\b/g, 'Repository Visualization')
    .replace(/\bGraphify extraction\b/g, 'Source Analysis')
    .replace(/\*Generated by \[graphify\]\(https:\/\/github\.com\/Graphify-Labs\/graphify\)\*/gi, '*Generated by Resilient Intelligence from the indexed snapshot*')
    .replace(/\bPart of the graphify knowledge wiki\b/gi, 'Part of the Resilient Intelligence repository wiki')
    .replace(/run `graphify query` to explore isolated nodes\./gi, 'use Ask RI or Explore → Queries (14) to inspect isolated nodes.')
    .replace(/\bAuto-generated by graphify\b/gi, 'Generated from committed repository structure')
    .replace(/\bgenerated by graphify\b/gi, 'generated from committed repository structure')
    .replace(/^#\s*Graph Report\s*-\s*graphify-presentation\b/gim, '# Architecture Report')
    .replace(/\bGraph Report\b/g, 'Architecture Report')
    .replace(/\bDiagnostic incremental preview\b/gi, 'Preview Knowledge Changes')
    .replace(/\bCorpus bound\b/g, 'Repository connected')
    .replace(/\bmodel-reasoned connections that need verification\b/gi, 'heuristic cross-file links extracted structurally (verify in source; no local LLM required)');
}

export interface StarterQuestion {
  prompt: string;
  category: 'overview' | 'reading' | 'calls' | 'dependencies' | 'impact' | 'history';
  supportedBy: string;
}

/**
 * Generate repository-specific starting questions mapped strictly to supported
 * RI deterministic retrieval operations (no fabricated prompts).
 */
export function isCallableHubLabel(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  if (trimmed.endsWith('()')) return true;
  if (/^[a-z_][a-z0-9_]*$/.test(trimmed)) return true;
  return false;
}

export function buildProjectStarters(input: {
  hubs?: Array<{ label?: string | null; id?: string | null }>;
  sampleModule?: string | null;
  hasHistory?: boolean;
}): StarterQuestion[] {
  const seen = new Set<string>();
  const cleanHubs: Array<{ name: string; callable: boolean }> = [];
  for (const h of input.hubs ?? []) {
    const raw = String(h.label ?? h.id ?? '').trim();
    const name = raw.replace(/\(\)$/, '');
    if (name.length <= 2 || name.includes(' ') || seen.has(name)) continue;
    seen.add(name);
    cleanHubs.push({ name, callable: raw.endsWith('()') || (isCallableHubLabel(raw) && !/^[A-Z]/.test(name)) });
  }
  const top = cleanHubs[0];
  const second = cleanHubs[1];
  const out: StarterQuestion[] = [];
  if (top) {
    out.push({ prompt: `Where is ${top.name} defined?`, category: 'reading', supportedBy: 'def' });
    if (top.callable) {
      out.push({ prompt: `Which functions call ${top.name}?`, category: 'calls', supportedBy: 'callers' });
      out.push({ prompt: `What does ${top.name} call?`, category: 'dependencies', supportedBy: 'callees' });
    } else {
      out.push({ prompt: `Explain how ${top.name} works`, category: 'overview', supportedBy: 'explain' });
    }
    out.push({ prompt: `What would be affected if I modified ${top.name}?`, category: 'impact', supportedBy: 'affected' });
  }
  if (second) {
    out.push({ prompt: `Explain how ${second.name} works`, category: 'overview', supportedBy: 'explain' });
  }
  if (input.sampleModule) {
    out.push({ prompt: `What imports ${input.sampleModule}?`, category: 'dependencies', supportedBy: 'importers' });
  }
  if (out.length === 0) {
    out.push({ prompt: 'What are the architectural hubs in this repository?', category: 'overview', supportedBy: 'god-nodes' });
  }
  return out.slice(0, 6);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export interface RawGraphEdgeRecord {
  source?: string;
  target?: string;
  _src?: string;
  _tgt?: string;
  relation?: string;
  confidence?: string;
  source_file?: string;
  source_location?: string;
  context?: string;
}

/**
 * Graphify may serialize graph.json with directed=false while preserving arc
 * direction via `_src`/`_tgt` or source->target order. Honor `_src`/`_tgt` first
 * without sorting endpoints or deduplicating directed edges.
 */
export function normalizeGraphifyEdgeDirection(edge: RawGraphEdgeRecord): {
  source: string;
  target: string;
  relation: string;
  confidence: string;
  source_file?: string;
  source_location?: string;
  context?: string;
} {
  return {
    source: String(edge._src ?? edge.source ?? ''),
    target: String(edge._tgt ?? edge.target ?? ''),
    relation: String(edge.relation ?? ''),
    confidence: String(edge.confidence ?? 'UNSPECIFIED'),
    source_file: edge.source_file,
    source_location: edge.source_location,
    context: edge.context,
  };
}

export function parseSourceLineNumber(location?: string | null): number {
  if (!location) return 1;
  const match = /(?:^|[^0-9])L?(\d+)(?:-\d+)?/i.exec(location);
  const parsed = match ? Number(match[1]) : 1;
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1;
}

export interface SourceCitation {
  path: string;
  line: number;
  label: string;
}

const CITATION_EXT = '(?:tsx|ts|jsx|mjs|cjs|js|py|json|yaml|yml|md|txt|sql|hcl|tf|go|rs|java|cs|cpp|h|c)';
const CITATION_RE = new RegExp(
  `(?:^|[\\s(\\['"\`,>])([A-Za-z0-9_.-]+(?:\\/[A-Za-z0-9_.-]+)*\\.${CITATION_EXT})(?![A-Za-z0-9_.-])(?:[:\\s]+(?:line\\s+)?L?(\\d+)|\\s*\\(line\\s+(\\d+)\\))?`,
  'gi',
);

/** Extract safe project-relative source file/line references from Graphify query outputs. */
export function extractSourceCitations(text: string): SourceCitation[] {
  if (!text) return [];
  const seen = new Map<string, SourceCitation>();
  CITATION_RE.lastIndex = 0;
  let match: RegExpExecArray | null = CITATION_RE.exec(text);
  while (match !== null) {
    const rel = match[1] ?? '';
    const lineRaw = match[2] ?? match[3];
    const line = lineRaw ? Math.max(1, Number(lineRaw) || 1) : 1;
    if (
      rel &&
      rel.toLowerCase() !== 'graph.json' &&
      !rel.startsWith('/') &&
      !rel.startsWith('.') &&
      !rel.includes('..')
    ) {
      const key = `${rel}:${line}`;
      if (!seen.has(key)) {
        seen.set(key, {
          path: rel,
          line,
          label: lineRaw ? `${rel}:${line}` : rel,
        });
      }
      if (seen.size >= 16) break;
    }
    match = CITATION_RE.exec(text);
  }
  return Array.from(seen.values());
}

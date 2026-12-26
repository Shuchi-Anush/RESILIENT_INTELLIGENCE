'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { Cpu, FileCode2, MessageSquareCode, ShieldAlert, Sparkles, XCircle } from 'lucide-react';
import {
  ApiError,
  cancelAnswerJob,
  fetchAnswerCapabilities,
  fetchAnswerJob,
  fetchGraphifyArchitecture,
  postProjectQuestion,
  postWorkMemory,
} from '@/lib/api/client';
import type {
  AnswerCapabilitiesDto,
  AnswerJobDto,
  AnswerProvider,
  ArchitectureDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import StatusBadge from '@/components/ui/StatusBadge';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';
import { markModuleComplete } from '@/lib/onboarding/academyState';
import { buildProjectStarters } from '@/lib/utils/identifiers';
import { PREFERRED_MODEL_KEY } from '@/features/diagnostics/SettingsAboutWorkspace';
import StructuralQueryWorkbench from '@/features/code-graph/StructuralQueryWorkbench';

interface Props {
  projectId?: string;
  initialQuestion?: string;
}

function nowMs(): number {
  return Date.now();
}

export default function AskWorkspace({ projectId, initialQuestion = '' }: Props) {
  const { openSource } = useSourceDrawer();
  const [question, setQuestion] = useState(initialQuestion);
  const [provider, setProvider] = useState<AnswerProvider>('structural');
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [caps, setCaps] = useState<AnswerCapabilitiesDto | null>(null);
  const [arch, setArch] = useState<ArchitectureDto | null>(null);
  const [job, setJob] = useState<AnswerJobDto | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [memoryStatus, setMemoryStatus] = useState<string | null>(null);
  const [savingMemory, setSavingMemory] = useState(false);
  const [correctionOpen, setCorrectionOpen] = useState(false);
  const [correctionText, setCorrectionText] = useState('');
  const pollRef = useRef<number | null>(null);
  const activeJobId = useRef<string | null>(null);

  useEffect(() => {
    if (!projectId) return;
    const ctrl = new AbortController();
    fetchAnswerCapabilities(projectId, ctrl.signal)
      .then((c) => {
        setCaps(c);
        const savedPref = (() => {
          try { return window.localStorage.getItem(PREFERRED_MODEL_KEY) ?? ''; } catch { return ''; }
        })();
        const prefAllowed = savedPref && (c.installed_models ?? []).some((m) => m.name === savedPref && m.selectable);
        setSelectedModel((prev) =>
          prev || (prefAllowed ? savedPref : '') || c.model || c.installed_models?.find((m) => m.selectable)?.name || '',
        );
      })
      .catch(() => setCaps(null));
    fetchGraphifyArchitecture(null, { bypassCache: true })
      .then(setArch)
      .catch(() => setArch(null));
    return () => {
      ctrl.abort();
      if (pollRef.current !== null) window.clearTimeout(pollRef.current);
    };
  }, [projectId]);

  const suggestedQuestions = buildProjectStarters({
    hubs: (arch?.highly_connected ?? []).map((h) => ({
      label: typeof h.label === 'string' ? h.label : null,
      id: typeof h.id === 'string' ? h.id : null,
    })),
    hasHistory: Boolean(arch?.snapshot && arch.snapshot.snapshot_sequence > 1),
  }).map((s) => s.prompt);

  function recordAnswer() {
    markModuleComplete('ask-grounded', 'action');
  }

  async function askQuestion(
    qText: string,
    chosenProvider: AnswerProvider = provider,
    chosenModel: string = selectedModel,
  ) {
    if (!projectId || !qText.trim() || submitting) return;
    if (pollRef.current !== null) {
      window.clearTimeout(pollRef.current);
      pollRef.current = null;
    }
    setSubmitting(true);
    setLatencyMs(null);
    setError(null);
    setMemoryStatus(null);
    setCorrectionOpen(false);
    setCorrectionText('');
    setQuestion(qText);
    const startedAt = nowMs();
    try {
      const created = await postProjectQuestion(
        projectId,
        qText.trim(),
        chosenProvider,
        chosenProvider === 'ollama' ? chosenModel : undefined,
      );
      setJob(created);
      activeJobId.current = created.id;

      const poll = async (jid: string) => {
        try {
          const cur = await fetchAnswerJob(projectId, jid);
          if (activeJobId.current !== jid) return;
          setJob(cur);
          if (cur.state === 'queued' || cur.state === 'running') {
            pollRef.current = window.setTimeout(() => void poll(jid), 350);
          } else {
            setLatencyMs(Math.max(1, nowMs() - startedAt));
            setSubmitting(false);
            if (cur.result?.outcome === 'evidence' && cur.result.facts.length > 0) recordAnswer();
          }
        } catch (err) {
          if (activeJobId.current !== jid) return;
          setError(err instanceof Error ? err : new Error(String(err)));
          setSubmitting(false);
        }
      };

      if (created.state === 'queued' || created.state === 'running') {
        pollRef.current = window.setTimeout(() => void poll(created.id), 250);
      } else {
        setLatencyMs(Math.max(1, nowMs() - startedAt));
        setSubmitting(false);
        if (created.result?.outcome === 'evidence' && created.result.facts.length > 0) recordAnswer();
      }
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
      setSubmitting(false);
    }
  }

  async function handleCancel() {
    if (!projectId || !job || (job.state !== 'queued' && job.state !== 'running')) return;
    try {
      const updated = await cancelAnswerJob(projectId, job.id);
      setJob(updated);
      activeJobId.current = null;
      if (pollRef.current !== null) {
        window.clearTimeout(pollRef.current);
        pollRef.current = null;
      }
      setSubmitting(false);
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    }
  }

  async function handleSaveMemory(outcome: 'useful' | 'dead_end' | 'corrected') {
    if (!projectId || !answer || savingMemory) return;
    if (outcome === 'corrected' && !correctionText.trim()) return;
    setSavingMemory(true);
    try {
      const sourceNodes = Array.from(
        new Set(answer.facts.map((f) => f.text.split('—')[0]?.trim() || f.citation.path).filter(Boolean)),
      ).slice(0, 10);
      const summary = answer.explanation || answer.message || answer.facts.map((f) => f.text).join('; ');
      const state = await postWorkMemory(projectId, {
        question: question.trim(),
        answer: summary.slice(0, 1800),
        source_nodes: sourceNodes,
        source_snapshot_hash: answer.snapshot?.snapshot_hash,
        corpus_id: answer.snapshot?.corpus_id,
        outcome,
        correction: outcome === 'corrected' ? correctionText.trim() : undefined,
      });
      setMemoryStatus(
        `Saved to Work Memory (${outcome}). ${state.memory_count} total ${state.memory_count === 1 ? 'record' : 'records'} · ${state.preferred.length} corroborated preferred ${state.preferred.length === 1 ? 'source' : 'sources'}.`,
      );
      setCorrectionOpen(false);
    } catch (err) {
      setMemoryStatus(err instanceof Error ? err.message : 'Failed to save work memory');
    } finally {
      setSavingMemory(false);
    }
  }

  if (!projectId) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        Select an indexed repository from the top bar or open one on{' '}
        <Link href="/" className="font-medium text-blue-700 hover:underline dark:text-blue-300">Overview</Link>{' '}
        to ask grounded codebase questions.
      </div>
    );
  }

  const answer = job?.result ?? null;
  const isRunning = job?.state === 'queued' || job?.state === 'running';
  const installedModels = caps?.installed_models ?? [];
  const selectableModels = installedModels.filter((m) => m.selectable);

  return (
    <div className="space-y-6">
      {/* Provider Readiness Banner */}
      <div className="ri-surface flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
            <Cpu size={15} className="text-blue-600 dark:text-blue-400" aria-hidden />
            Retrieval &amp; Inference Runtime:
          </span>
          <StatusBadge status={caps?.ollama_available ? 'ONLINE' : 'OFFLINE'} />
          <span className="text-slate-600 dark:text-slate-300">
            {caps?.ollama_available
              ? (() => {
                  const total = installedModels.length;
                  const eligible = selectableModels.length;
                  const countText =
                    total > 0 && eligible < total
                      ? `${eligible} of ${total} local GGUF models eligible`
                      : `${eligible || 1} local GGUF ${(eligible || 1) === 1 ? 'model' : 'models'}`;
                  return `Local Ollama ready (${selectedModel || caps.model || 'auto'}, ${countText}) · Deterministic Graph retrieval always active`;
                })()
              : `Deterministic graph retrieval active · Local AI unavailable (${caps?.reason ?? 'service stopped'})`}
          </span>
          {caps?.native_mcp_available && (
            <Link
              href="/integrations"
              prefetch={false}
              className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-800 hover:bg-emerald-100 dark:bg-emerald-950/40 dark:text-emerald-200"
            >
              RI Agent Interface ready
            </Link>
          )}
        </div>
        <Link href="/settings" prefetch={false} className="font-medium text-[var(--color-accent-text)] hover:underline">
          Model settings →
        </Link>
      </div>

      {/* Question Input & Provider Controls */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void askQuestion(question);
        }}
        className="ri-surface p-5 space-y-4"
      >
        <div className="space-y-2">
          <label htmlFor="ask-ri-input" className="block text-sm font-medium text-slate-800 dark:text-slate-100">
            Ask about symbols, callers, callees, modules, or architecture
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              id="ask-ri-input"
              type="text"
              minLength={3}
              maxLength={400}
              required
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="e.g. Where is your main handler defined?"
              className="flex-1 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100"
            />
            <select
              aria-label="Answer provider"
              value={provider}
              onChange={(e) => setProvider(e.target.value as AnswerProvider)}
              className="rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              <option value="structural">Deterministic Graph Retrieval</option>
              <option value="ollama">
                Local Ollama ({selectedModel || caps?.model || 'fallback if unavailable'})
              </option>
            </select>
            {provider === 'ollama' && installedModels.length > 0 && (
              <select
                aria-label="Ollama model"
                value={selectedModel}
                onChange={(e) => setSelectedModel(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2.5 py-2 font-mono text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              >
                {installedModels.map((m) => (
                  <option key={m.name} value={m.name} disabled={!m.selectable}>
                    {m.name} ({m.size_gib} GiB{!m.selectable ? ` · ${m.role}` : ''})
                  </option>
                ))}
              </select>
            )}
            {isRunning ? (
              <button
                type="button"
                onClick={() => { void handleCancel(); }}
                className="inline-flex items-center justify-center gap-1.5 rounded-md border border-red-300 bg-red-50 px-4 py-2 text-sm font-medium text-red-700 hover:bg-red-100 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300"
              >
                <XCircle size={15} aria-hidden /> Cancel
              </button>
            ) : (
              <button
                type="submit"
                disabled={submitting || question.trim().length < 3}
                className="inline-flex items-center justify-center gap-1.5 rounded-md bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50 dark:bg-blue-600 dark:hover:bg-blue-500"
              >
                <MessageSquareCode size={15} aria-hidden /> Ask RI
              </button>
            )}
          </div>
        </div>

        {/* Repository-specific suggested prompts */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1 font-medium text-slate-500 dark:text-slate-400">
            <Sparkles size={13} aria-hidden /> Suggested:
          </span>
          {suggestedQuestions.map((sq) => (
            <button
              key={sq}
              type="button"
              disabled={submitting}
              onClick={() => { void askQuestion(sq); }}
              className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-slate-700 hover:border-blue-300 hover:bg-blue-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-blue-950/40"
            >
              {sq}
            </button>
          ))}
        </div>
      </form>

      {error && <ErrorBanner error={error} />}

      {isRunning && (
        <div role="status" className="flex items-center gap-3 rounded-lg border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-200">
          <LoadingSpinner />
          <span>
            Retrieving structural graph records{provider === 'ollama' ? ' and running bounded CPU fact selection' : ''}…
          </span>
        </div>
      )}

      {job?.state === 'cancelled' && (
        <div role="status" className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
          Question cancelled before completion.
        </div>
      )}

      {job?.state === 'failed' && job.error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
          {job.error}
        </div>
      )}

      {/* Grounded Answer Card */}
      {answer && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3 dark:border-slate-800">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge
                status={
                  answer.outcome === 'evidence'
                    ? 'CURRENT'
                    : answer.outcome === 'stale_snapshot'
                      ? 'STALE'
                      : 'UNKNOWN'
                }
              />
              <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
                Outcome: {answer.outcome.replace(/_/g, ' ')}
              </span>
              <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                provider: {answer.provider}
                {answer.provider === 'ollama' && (answer.model_used || caps?.model)
                  ? ` (${answer.model_used ?? caps?.model})`
                  : ''}
              </span>
              {answer.routed_strategy && (
                <span className="rounded bg-blue-50 px-2 py-0.5 font-mono text-[11px] text-blue-800 dark:bg-blue-950/50 dark:text-blue-200">
                  route: {answer.routed_strategy}
                </span>
              )}
              {answer.snapshot && (
                <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                  snapshot #{answer.snapshot.snapshot_sequence}
                </span>
              )}
              {latencyMs != null && (
                <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                  · {(latencyMs / 1000).toFixed(2)}s
                </span>
              )}
            </div>
            <span className="text-[11px] text-slate-500 dark:text-slate-400">
              Verified read-only against committed source bytes; does not mutate beliefs.
            </span>
          </div>

          {((answer.matched_operations && answer.matched_operations.length > 0) ||
            (answer.vocab_tokens && answer.vocab_tokens.length > 0)) && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500 dark:text-slate-400">
              {answer.matched_operations && answer.matched_operations.length > 0 && (
                <span>
                  Structural operations:{' '}
                  <span className="font-mono text-slate-700 dark:text-slate-300">
                    {answer.matched_operations.join(', ')}
                  </span>
                </span>
              )}
              {answer.vocab_tokens && answer.vocab_tokens.length > 0 && (
                <span>
                  · Vocab tokens:{' '}
                  <span className="font-mono text-slate-700 dark:text-slate-300">
                    {answer.vocab_tokens.join(', ')}
                  </span>
                </span>
              )}
            </div>
          )}

          {answer.fallback_reason && (
            <div role="status" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
              <strong>Fallback from {answer.requested_provider}:</strong> {answer.fallback_reason}
            </div>
          )}

          {answer.outcome === 'stale_snapshot' && (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
              <div className="flex items-center gap-2">
                <ShieldAlert size={16} aria-hidden />
                <span>{answer.message}</span>
              </div>
              <Link href="/changes" prefetch={false} className="rounded bg-amber-700 px-3 py-1 text-xs font-medium text-white hover:bg-amber-800">
                Review Changes &amp; Refresh →
              </Link>
            </div>
          )}

          {answer.outcome !== 'stale_snapshot' && (
            <p className="text-sm text-slate-700 dark:text-slate-200">{answer.message}</p>
          )}

          {answer.explanation && (
            <div className="rounded-md border border-indigo-200 bg-indigo-50/70 p-3.5 space-y-1.5 dark:border-indigo-900 dark:bg-indigo-950/30">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="font-semibold uppercase tracking-wide text-indigo-800 dark:text-indigo-200">
                  Model-selected evidence ({answer.model_used ?? answer.provider})
                </span>
                <span className="rounded bg-indigo-100 px-2 py-0.5 font-medium text-indigo-900 dark:bg-indigo-900/60 dark:text-indigo-200">
                  Non-authoritative · Grounded in verified citations only
                </span>
              </div>
              <p className="text-sm leading-relaxed text-slate-800 dark:text-slate-100 whitespace-pre-wrap">
                {answer.explanation}
              </p>
            </div>
          )}

          {answer.structural_summary && (
            <details className="rounded border border-slate-200 bg-slate-50/80 dark:border-slate-800 dark:bg-slate-950/50">
              <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-slate-700 dark:text-slate-300">
                Structural Output ({answer.routed_strategy ?? 'graph query'})
              </summary>
              <pre className="overflow-x-auto border-t border-slate-200 px-3 py-2 font-mono text-[11px] leading-relaxed text-slate-700 dark:border-slate-800 dark:text-slate-300 whitespace-pre-wrap">
                {answer.structural_summary}
              </pre>
            </details>
          )}

          {answer.facts.length > 0 && (
            <ul className="divide-y divide-slate-900/[0.06] dark:divide-slate-100/[0.07]">
              {answer.facts.map((fact) => (
                <li key={fact.id} className="py-3.5 space-y-2 first:pt-1 last:pb-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="rounded bg-[var(--color-accent-soft)] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[var(--color-accent-text)]">
                        {fact.id}
                      </span>
                      <span className="font-mono text-xs font-semibold text-slate-900 dark:text-slate-100 break-words">
                        {fact.text}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-3 text-xs font-medium">
                      <button
                        type="button"
                        onClick={() => openSource(fact.citation.path, fact.citation.line, projectId)}
                        className="inline-flex items-center gap-1 text-[var(--color-accent-text)] hover:underline"
                      >
                        <FileCode2 size={13} aria-hidden />
                        {fact.citation.path}:{fact.citation.line}
                      </button>
                      <Link
                        href={`/evidence?source_file=${encodeURIComponent(fact.citation.path)}`}
                        prefetch={false}
                        className="text-slate-500 hover:text-slate-900 hover:underline dark:text-slate-400 dark:hover:text-slate-100"
                      >
                        Evidence
                      </Link>
                    </div>
                  </div>
                  <pre className="overflow-x-auto rounded-lg bg-[var(--color-surface-subtle)] px-3.5 py-2.5 font-mono text-xs text-slate-800 dark:text-slate-200">
                    {fact.citation.excerpt}
                    {fact.citation.excerpt_truncated ? ' …' : ''}
                  </pre>
                  <details className="text-[10.5px] text-slate-500 dark:text-slate-400">
                    <summary className="cursor-pointer select-none hover:underline">Citation integrity</summary>
                    <span className="font-mono">sha256 {fact.citation.sha256} · {fact.citation.id}</span>
                  </details>
                </li>
              ))}
            </ul>
          )}

          {answer.outcome === 'evidence' && (
            <div className="border-t border-slate-200 pt-3 space-y-2 dark:border-slate-800">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-slate-600 dark:text-slate-300">Work Memory (Non-authoritative):</span>
                  <button
                    type="button"
                    disabled={savingMemory}
                    onClick={() => { void handleSaveMemory('useful'); }}
                    className="rounded border border-emerald-300 bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-emerald-800 hover:bg-emerald-100 disabled:opacity-50 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200"
                  >
                    Save as Useful Memory
                  </button>
                  <button
                    type="button"
                    disabled={savingMemory}
                    onClick={() => { void handleSaveMemory('dead_end'); }}
                    className="rounded border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
                  >
                    Mark Dead End
                  </button>
                  <button
                    type="button"
                    disabled={savingMemory}
                    onClick={() => setCorrectionOpen((open) => !open)}
                    className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  >
                    Log Correction
                  </button>
                </div>
                <Link href="/integrations#work-memory" prefetch={false} className="text-[11px] font-medium text-blue-700 hover:underline dark:text-blue-300">
                  View LESSONS.md &amp; Work Memory →
                </Link>
              </div>
              {correctionOpen && (
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    id="ask-correction-input"
                    name="ask_correction"
                    type="text"
                    value={correctionText}
                    onChange={(e) => setCorrectionText(e.target.value)}
                    placeholder="Record factual correction for future sessions…"
                    className="flex-1 min-w-64 rounded-lg bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-xs text-slate-800 dark:text-slate-100"
                  />
                  <button
                    type="button"
                    disabled={savingMemory || !correctionText.trim()}
                    onClick={() => { void handleSaveMemory('corrected'); }}
                    className="rounded bg-blue-700 px-3 py-1 text-xs font-medium text-white hover:bg-blue-800 disabled:opacity-50"
                  >
                    Save Correction
                  </button>
                </div>
              )}
              {memoryStatus && (
                <p className="text-xs text-emerald-700 dark:text-emerald-300">{memoryStatus}</p>
              )}
            </div>
          )}
        </section>
      )}

      {/* Advanced Deterministic Structural Queries (14 operations) */}
      <details className="ri-surface">
        <summary className="cursor-pointer select-none px-5 py-3.5 text-xs font-medium text-slate-700 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white">
          Advanced deterministic lookup (14 operations: callers, callees, path, impact, outline, cycles…)
        </summary>
        <div className="border-t border-slate-900/[0.06] p-4 dark:border-slate-100/[0.07]">
          <StructuralQueryWorkbench />
        </div>
      </details>
    </div>
  );
}

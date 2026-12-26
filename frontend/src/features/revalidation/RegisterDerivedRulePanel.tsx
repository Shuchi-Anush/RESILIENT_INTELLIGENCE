'use client';

import { useEffect, useMemo, useState } from 'react';
import { Search } from 'lucide-react';
import {
  ApiError,
  fetchAssertions,
  fetchDerivedBeliefs,
  postRegisterDerivedRule,
} from '@/lib/api/client';
import type {
  AssertionModelDto,
  DerivedBeliefViewDto,
  RegisterDerivedRuleResponseDto,
} from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import { decodeReadableText, formatReadableEvidence } from '@/lib/utils/identifiers';

const RULE_OPTIONS: Array<{ id: string; title: string; hint: string }> = [
  { id: 'DIRECT_EXACT', title: 'DIRECT_EXACT — Single direct assertion', hint: 'Use {} for params.' },
  { id: 'R1_MULTI_EVIDENCE_COUPLING', title: 'R1_MULTI_EVIDENCE_COUPLING — Anchor + min outbound', hint: 'Required JSON keys: {"anchor_evidence_id": "...", "subject_id": "...", "min_outbound": 2}' },
  { id: 'R2_ALTERNATIVE_SUPPORT', title: 'R2_ALTERNATIVE_SUPPORT — Disjunctive (any active)', hint: 'Use {} for params. Holds while at least one selected evidence assertion remains active.' },
  { id: 'R3_CONJUNCTIVE_GATE', title: 'R3_CONJUNCTIVE_GATE — Conjunctive (all active)', hint: 'Use {} for params. Requires all selected evidence and parent beliefs simultaneously.' },
  { id: 'R4_TRANSITIVE_DERIVED_CHAIN', title: 'R4_TRANSITIVE_DERIVED_CHAIN — Downstream chain', hint: 'Use {} for params. Propagates upstream parent belief changes downstream.' },
  { id: 'R5_DIAMOND_CONVERGENCE', title: 'R5_DIAMOND_CONVERGENCE — Shared ancestor DAG', hint: 'Use {} for params.' },
  { id: 'R6_CONFLICT_AND_ISOLATION', title: 'R6_CONFLICT_AND_ISOLATION — Conflict / grounding check', hint: 'Required JSON keys: {"subject_id": "...", "mode": "claim_consistency" | "grounding_check"}' },
];

export default function RegisterDerivedRulePanel({ onRegistered }: { onRegistered?: () => void } = {}) {
  const [beliefId, setBeliefId] = useState('');
  const [ruleId, setRuleId] = useState('R2_ALTERNATIVE_SUPPORT');
  const [evidenceIdsText, setEvidenceIdsText] = useState('');
  const [parentIdsText, setParentIdsText] = useState('');
  const [paramsJson, setParamsJson] = useState('{}');
  const [assertions, setAssertions] = useState<AssertionModelDto[]>([]);
  const [derived, setDerived] = useState<DerivedBeliefViewDto[]>([]);
  const [evSearch, setEvSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [result, setResult] = useState<RegisterDerivedRuleResponseDto | null>(null);

  useEffect(() => {
    Promise.all([
      fetchAssertions(undefined, undefined, { bypassCache: true }).catch(() => [] as AssertionModelDto[]),
      fetchDerivedBeliefs(undefined, { bypassCache: true }).catch(() => [] as DerivedBeliefViewDto[]),
    ]).then(([a, d]) => {
      setAssertions(a);
      setDerived(d);
    });
  }, [result]);

  const selectedEvSet = useMemo(
    () => new Set(evidenceIdsText.split(',').map((x) => x.trim()).filter(Boolean)),
    [evidenceIdsText],
  );

  // Fixes the silent 100-item truncation bug: searches and displays ALL active assertions!
  const filteredAssertions = useMemo(() => {
    const q = evSearch.trim().toLowerCase();
    return assertions.filter((a) => {
      if (!q) return true;
      const fmt = formatReadableEvidence(a);
      return `${fmt.readableTitle} ${decodeReadableText(a.evidence_id)} ${a.source_file}`
        .toLowerCase()
        .includes(q);
    });
  }, [assertions, evSearch]);

  function toggleEvidence(evId: string) {
    const cur = evidenceIdsText.split(',').map((x) => x.trim()).filter(Boolean);
    const next = cur.includes(evId) ? cur.filter((x) => x !== evId) : [...cur, evId];
    setEvidenceIdsText(next.join(', '));
  }

  function appendCsv(current: string, item: string): string {
    const existing = current.split(',').map((x) => x.trim()).filter(Boolean);
    if (existing.includes(item)) return current;
    return [...existing, item].join(', ');
  }

  async function handleRegister(e: React.FormEvent) {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError(null);
    setResult(null);

    try {
      let params: Record<string, unknown> = {};
      try {
        params = JSON.parse(paramsJson || '{}') as Record<string, unknown>;
      } catch {
        setError(new Error('Invalid JSON in params field.'));
        setLoading(false);
        return;
      }
      const splitCsv = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean);

      const res = await postRegisterDerivedRule({
        belief_id: beliefId.trim(),
        rule_id: ruleId,
        params,
        evidence_ids: splitCsv(evidenceIdsText),
        parent_belief_ids: splitCsv(parentIdsText),
      });
      setResult(res);
      onRegistered?.();
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setLoading(false);
    }
  }

  const ruleMeta = RULE_OPTIONS.find((r) => r.id === ruleId) ?? RULE_OPTIONS[0]!;

  return (
    <form onSubmit={(e) => void handleRegister(e)} className="space-y-4 p-5">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="block space-y-1 text-xs font-medium text-slate-700 dark:text-slate-200" htmlFor="reg-bid">
          <span>Derived belief identifier</span>
          <input
            id="reg-bid"
            name="belief_id"
            type="text"
            required
            value={beliefId}
            onChange={(e) => setBeliefId(e.target.value)}
            placeholder="derived:alt:my_check"
            className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 font-mono text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] dark:text-slate-100"
          />
        </label>
        <label className="block space-y-1 text-xs font-medium text-slate-700 dark:text-slate-200" htmlFor="reg-rid">
          <span>Derivation rule</span>
          <select
            id="reg-rid"
            name="rule_id"
            value={ruleId}
            onChange={(e) => setRuleId(e.target.value)}
            className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] dark:text-slate-100"
          >
            {RULE_OPTIONS.map((r) => (
              <option key={r.id} value={r.id}>{r.title}</option>
            ))}
          </select>
        </label>
      </div>

      {/* Full searchable checklist covering ALL active assertions (zero silent 100-item truncation!) */}
      <div className="ri-surface-subtle p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-semibold text-slate-800 dark:text-slate-100">
            Select supporting evidence assertions ({selectedEvSet.size} selected · {assertions.length} total available)
          </span>
          <label className="flex items-center gap-1.5 rounded-md bg-white px-2.5 py-1 dark:bg-slate-900">
            <Search size={13} aria-hidden className="text-slate-400" />
            <input
              id="reg-ev-search"
              name="evidence_search"
              type="text"
              value={evSearch}
              onChange={(e) => setEvSearch(e.target.value)}
              placeholder={`Search all ${assertions.length} assertions…`}
              aria-label="Search all active assertions"
              className="w-52 bg-transparent text-xs text-slate-900 focus:outline-none dark:text-slate-100"
            />
          </label>
        </div>

        <div className="max-h-56 overflow-y-auto rounded-lg bg-white divide-y divide-slate-900/[0.05] dark:bg-slate-900 dark:divide-slate-100/[0.06]">
          {filteredAssertions.length === 0 ? (
            <p className="p-3 text-xs text-slate-500">No assertions matched &ldquo;{evSearch}&rdquo;.</p>
          ) : (
            filteredAssertions.map((a) => {
              const fmt = formatReadableEvidence(a);
              const checked = selectedEvSet.has(a.evidence_id);
              return (
                <label
                  key={a.evidence_id}
                  className={
                    checked
                      ? 'flex cursor-pointer items-start gap-2.5 bg-[var(--color-accent-soft)] px-3 py-2 text-xs'
                      : 'flex cursor-pointer items-start gap-2.5 px-3 py-2 text-xs hover:bg-[var(--color-surface-subtle)]'
                  }
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleEvidence(a.evidence_id)}
                    className="mt-0.5 shrink-0"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block font-medium text-slate-900 dark:text-slate-100">
                      {decodeReadableText(fmt.readableTitle)}
                    </span>
                    <span className="block font-mono text-[10.5px] text-slate-500 dark:text-slate-400">
                      {decodeReadableText(a.source_file)}{a.source_locations[0] ? `:${a.source_locations[0]}` : ''} · {a.kind}
                    </span>
                  </span>
                </label>
              );
            })
          )}
        </div>

        <details className="text-[11px] text-slate-500 dark:text-slate-400">
          <summary className="cursor-pointer select-none hover:underline">Edit raw evidence IDs directly</summary>
          <input
            id="reg-eids"
            name="evidence_ids"
            type="text"
            value={evidenceIdsText}
            onChange={(e) => setEvidenceIdsText(e.target.value)}
            placeholder="e1@a.py, e2@b.py"
            className="mt-1.5 w-full rounded-md bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 dark:bg-slate-900 dark:text-slate-100"
          />
        </details>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="space-y-1">
          <label className="block text-xs font-medium text-slate-700 dark:text-slate-200" htmlFor="reg-pids">
            Parent derived belief IDs (optional)
          </label>
          <input
            id="reg-pids"
            name="parent_belief_ids"
            type="text"
            value={parentIdsText}
            onChange={(e) => setParentIdsText(e.target.value)}
            placeholder="derived:upstream_gate"
            className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 font-mono text-xs text-slate-900 focus:outline-none dark:text-slate-100"
          />
          {derived.length > 0 && (
            <select
              id="reg-pick-parent"
              name="pick_parent_belief"
              aria-label="Append parent derived belief"
              defaultValue=""
              onChange={(e) => {
                if (e.target.value) setParentIdsText((cur) => appendCsv(cur, e.target.value));
                e.target.value = '';
              }}
              className="w-full rounded-md bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-xs text-slate-700 dark:text-slate-300"
            >
              <option value="">+ Append from {derived.length} derived beliefs…</option>
              {derived.map((d) => (
                <option key={d.belief_id} value={d.belief_id}>
                  {decodeReadableText(d.belief_id)} ({d.rule_id})
                </option>
              ))}
            </select>
          )}
        </div>

        <label className="block space-y-1 text-xs font-medium text-slate-700 dark:text-slate-200" htmlFor="reg-params">
          <span>Rule parameters (JSON)</span>
          <input
            id="reg-params"
            name="rule_params"
            type="text"
            value={paramsJson}
            onChange={(e) => setParamsJson(e.target.value)}
            className="w-full rounded-lg bg-[var(--color-surface-subtle)] px-3 py-2 font-mono text-xs text-slate-900 focus:outline-none dark:text-slate-100"
          />
          <span className="block text-[11px] font-normal text-slate-500 dark:text-slate-400">
            {ruleMeta.hint}
          </span>
        </label>
      </div>

      <button type="submit" disabled={loading} className="ri-btn-primary">
        {loading ? 'Registering…' : 'Register derived belief rule'}
      </button>

      {error && <ErrorBanner error={error} />}

      {result && (
        <div className="ri-surface-subtle bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200">
          Registered <span className="font-mono font-semibold">{result.registered}</span> ({result.rule_id}) —{' '}
          {result.derived_belief_count} derived beliefs evaluated.
        </div>
      )}
    </form>
  );
}

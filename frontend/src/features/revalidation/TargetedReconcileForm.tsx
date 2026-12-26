'use client';

import { useEffect, useState } from 'react';
import {
  ApiError,
  fetchStatus,
  postDerivedReconcile,
  postGenerateCodeGraph,
  postReconcile,
} from '@/lib/api/client';
import type { DerivedReconcileResponseDto, ReconcileResponseDto } from '@/lib/api/types';
import ImpactVsAvoidedReport from './ImpactVsAvoidedReport';
import ErrorBanner from '@/components/ui/ErrorBanner';

type Mode = 'global' | 'file' | 'explicit';
type EndpointMode = 'standard' | 'derived';

interface Props {
  onReconciled?: () => void;
}

export default function TargetedReconcileForm({ onReconciled }: Props = {}) {
  const [endpointMode, setEndpointMode] = useState<EndpointMode>('standard');
  const [mode, setMode] = useState<Mode>('global');
  const [codebasePath, setCodebasePath] = useState('');
  const [boundCorpusRoot, setBoundCorpusRoot] = useState<string | null>(null);
  const [changedFile, setChangedFile] = useState('');
  const [assertionsJson, setAssertionsJson] = useState('');
  const [validTime, setValidTime] = useState('');
  const [validTo, setValidTo] = useState('');
  const [loading, setLoading] = useState(false);
  const [refreshingGraph, setRefreshingGraph] = useState(false);
  const [graphRefreshed, setGraphRefreshed] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [result, setResult] = useState<ReconcileResponseDto | null>(null);
  const [derivedResult, setDerivedResult] = useState<DerivedReconcileResponseDto | null>(null);

  useEffect(() => {
    let active = true;
    fetchStatus({ bypassCache: true })
      .then((s) => {
        if (active) setBoundCorpusRoot(s.corpus_root ?? null);
      })
      .catch(() => {
        // Reconcile endpoint reports reachability on submit
      });
    return () => { active = false; };
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError(null);
    setResult(null);
    setDerivedResult(null);
    setGraphRefreshed(false);

    try {
      let newAssertions = null;
      if (mode === 'explicit') {
        try {
          newAssertions = JSON.parse(assertionsJson) as unknown[];
        } catch {
          setError(new Error('Invalid JSON in assertions field.'));
          setLoading(false);
          return;
        }
      }

      const trimmedPath = codebasePath.trim();
      const effectiveCodebasePath =
        mode === 'global'
          ? (trimmedPath || boundCorpusRoot || null)
          : (trimmedPath || null);

      const payload = {
        codebase_path: effectiveCodebasePath,
        changed_file: mode === 'file' ? (changedFile.trim() || null) : null,
        valid_time: validTime ? new Date(validTime).toISOString() : null,
        valid_to: validTo ? new Date(validTo).toISOString() : null,
        new_assertions: mode === 'explicit' ? (newAssertions as never) : null,
      };

      if (endpointMode === 'derived') {
        const res = await postDerivedReconcile(payload);
        setDerivedResult(res);
      } else {
        const res = await postReconcile(payload);
        setResult(res);
      }
      onReconciled?.();
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setLoading(false);
    }
  }

  async function handleRefreshGraph() {
    if (refreshingGraph) return;
    setRefreshingGraph(true);
    setError(null);
    try {
      await postGenerateCodeGraph();
      setGraphRefreshed(true);
    } catch (err) {
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setRefreshingGraph(false);
    }
  }

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Authoritative Reconciliation &amp; Revalidation
          </h2>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Runs full Source Analysis and updates committed beliefs and dependency revalidation state.
          </p>
        </div>
        <select
          aria-label="Reconcile endpoint mode"
          value={endpointMode}
          onChange={(e) => setEndpointMode(e.target.value as EndpointMode)}
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
        >
          <option value="standard">Authoritative revalidation</option>
          <option value="derived">Derived comparator focus</option>
        </select>
      </div>

      <form onSubmit={(e) => { void handleSubmit(e); }} className="space-y-4">
        <div className="flex flex-wrap gap-4">
          {(['global', 'file', 'explicit'] as Mode[]).map((m) => (
            <label key={m} className="flex items-center gap-1.5 text-sm cursor-pointer text-slate-700 dark:text-slate-200">
              <input
                type="radio"
                name="mode"
                value={m}
                checked={mode === m}
                onChange={() => setMode(m)}
                className="accent-blue-600"
              />
              <span>
                {m === 'global'
                  ? 'Full Bound Corpus (--force)'
                  : m === 'file'
                    ? 'Scoped Changed File'
                    : 'Explicit Assertions JSON'}
              </span>
            </label>
          ))}
        </div>

        <div>
          <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1" htmlFor="rc-path">
            Codebase path <span className="font-normal text-slate-400">(defaults to bound corpus)</span>
          </label>
          <input
            id="rc-path"
            type="text"
            value={codebasePath}
            onChange={(e) => setCodebasePath(e.target.value)}
            placeholder={boundCorpusRoot ? `Bound corpus: ${boundCorpusRoot}` : 'Backend workspace corpus path'}
            className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
          />
        </div>

        {mode === 'file' && (
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1" htmlFor="rc-file">
              Changed file (corpus-relative) <span className="font-normal text-red-500">*</span>
            </label>
            <input
              id="rc-file"
              type="text"
              required
              value={changedFile}
              onChange={(e) => setChangedFile(e.target.value)}
              placeholder="src/module.py"
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </div>
        )}

        {mode === 'explicit' && (
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1" htmlFor="rc-json">
              New assertions <span className="font-normal text-slate-400">(JSON array)</span>
            </label>
            <textarea
              id="rc-json"
              rows={5}
              value={assertionsJson}
              onChange={(e) => setAssertionsJson(e.target.value)}
              placeholder='[{"evidence_id": "...", ...}]'
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1" htmlFor="rc-vt">
              Valid time <span className="font-normal text-slate-400">(optional domain start)</span>
            </label>
            <input
              id="rc-vt"
              type="datetime-local"
              value={validTime}
              onChange={(e) => setValidTime(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1" htmlFor="rc-vto">
              Valid to <span className="font-normal text-slate-400">(optional domain end)</span>
            </label>
            <input
              id="rc-vto"
              type="datetime-local"
              value={validTo}
              onChange={(e) => setValidTo(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={loading}
            className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {loading ? 'Reconciling (Forced Extraction)…' : 'Run Authoritative Reconcile'}
          </button>

          {(result || derivedResult) && (
            <button
              type="button"
              disabled={refreshingGraph}
              onClick={() => { void handleRefreshGraph(); }}
              className="rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              {refreshingGraph
                ? 'Refreshing Graph Presentation…'
                : graphRefreshed
                  ? 'Presentation & Canvas Refreshed ✓'
                  : 'Refresh Code Graph Presentation'}
            </button>
          )}
        </div>
      </form>

      {error && <ErrorBanner error={error} />}
      <ImpactVsAvoidedReport result={result} derivedOnlyResult={derivedResult} />
    </div>
  );
}

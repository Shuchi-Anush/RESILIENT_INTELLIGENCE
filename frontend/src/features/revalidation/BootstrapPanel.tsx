'use client';

import { useState } from 'react';
import { postBootstrap, ApiError } from '@/lib/api/client';
import type { BootstrapResponseDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';

interface BootstrapPanelProps {
  onSuccess?: () => void;
}

export default function BootstrapPanel({ onSuccess }: BootstrapPanelProps = {}) {
  const [codebasePath, setCodebasePath] = useState('');
  const [validTime, setValidTime] = useState('');
  const [validTo, setValidTo] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [result, setResult] = useState<BootstrapResponseDto | null>(null);
  const [alreadyBound, setAlreadyBound] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError(null);
    setAlreadyBound(false);
    setResult(null);
    try {
      const res = await postBootstrap({
        codebase_path: codebasePath.trim() || null,
        valid_time: validTime ? new Date(validTime).toISOString() : null,
        valid_to: validTo ? new Date(validTo).toISOString() : null,
      });
      setResult(res);
      onSuccess?.();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setAlreadyBound(true);
      } else {
        setError(err instanceof Error ? err : new Error(String(err)));
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
      <h2 className="text-base font-semibold text-slate-800">Bootstrap</h2>
      <p className="text-sm text-slate-500">
        Initialise the knowledge store from a codebase. Runs the full extraction, belief creation, and derived R1 discovery pipeline.
      </p>

      <form onSubmit={(e) => { void handleSubmit(e); }} className="space-y-3">
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1" htmlFor="bs-path">
            Codebase path <span className="font-normal text-slate-400">(optional)</span>
          </label>
          <input
            id="bs-path"
            type="text"
            value={codebasePath}
            onChange={(e) => setCodebasePath(e.target.value)}
            placeholder="Backend workspace path (leave blank for default corpus)"
            className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-blue-600 focus:ring-2 focus:ring-blue-600"
          />
        </div>
        <div className="flex gap-3">
          <div className="flex-1">
            <label className="block text-xs font-medium text-slate-600 mb-1" htmlFor="bs-vt">
              Valid time <span className="font-normal text-slate-500">(optional)</span>
            </label>
            <input
              id="bs-vt"
              type="datetime-local"
              value={validTime}
              onChange={(e) => setValidTime(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-blue-600 focus:ring-2 focus:ring-blue-600"
            />
          </div>
          <div className="flex-1">
            <label className="block text-xs font-medium text-slate-600 mb-1" htmlFor="bs-vto">
              Valid to <span className="font-normal text-slate-500">(optional)</span>
            </label>
            <input
              id="bs-vto"
              type="datetime-local"
              value={validTo}
              onChange={(e) => setValidTo(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-blue-600 focus:ring-2 focus:ring-blue-600"
            />
          </div>
        </div>
        <button
          type="submit"
          disabled={loading}
          className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {loading ? 'Running…' : 'Run Bootstrap'}
        </button>
      </form>

      {alreadyBound && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          Corpus already bound — use the Reconcile panel below to update.
        </div>
      )}
      {error && <ErrorBanner error={error} />}

      {result && (
        <div className="rounded-lg border border-green-200 bg-green-50 p-4 text-sm space-y-1">
          <p className="font-semibold text-green-800">{result.message}</p>
          {result.codebase_path && <p className="text-green-700 font-mono text-xs">{result.codebase_path}</p>}
          <dl className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs mt-2">
            <dt className="text-green-600">Corpus ID</dt>
            <dd className="font-mono text-green-800">{result.corpus_id ?? '—'}</dd>
            <dt className="text-green-600">Contract</dt>
            <dd className="font-mono text-green-800">
              {result.contract_version ?? '—'}
            </dd>
            <dt className="text-green-600">Assertions</dt>
            <dd className="text-green-800">{result.assertion_count}</dd>
            <dt className="text-green-600">Beliefs (Derived)</dt>
            <dd className="text-green-800">
              {result.belief_count}
              {result.derived_belief_count !== undefined && ` (${result.derived_belief_count} derived)`}
            </dd>
            <dt className="text-green-600">System time</dt>
            <dd className="font-mono text-green-800">{result.system_time ?? '—'}</dd>
          </dl>
        </div>
      )}
    </div>
  );
}

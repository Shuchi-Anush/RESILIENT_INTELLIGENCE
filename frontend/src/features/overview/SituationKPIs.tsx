'use client';

import { useEffect, useState, useCallback } from 'react';
import { fetchStatus, fetchBeliefs, fetchDerivedBeliefs, ApiError } from '@/lib/api/client';
import type { StatusResponseDto, BeliefModelDto, DerivedBeliefViewDto } from '@/lib/api/types';
import MetricCard from '@/components/ui/MetricCard';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import ErrorBanner from '@/components/ui/ErrorBanner';

export default function SituationKPIs() {
  const [status, setStatus] = useState<StatusResponseDto | null>(null);
  const [beliefs, setBeliefs] = useState<BeliefModelDto[] | null>(null);
  const [derived, setDerived] = useState<DerivedBeliefViewDto[]>([]);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchAll = useCallback(async () => {
    const [s, b, d] = await Promise.all([
      fetchStatus(),
      fetchBeliefs(),
      fetchDerivedBeliefs().catch(() => [] as DerivedBeliefViewDto[]),
    ]);
    return { s, b, d };
  }, []);

  const retry = useCallback(() => {
    setLoading(true);
    fetchAll()
      .then(({ s, b, d }) => {
        setStatus(s);
        setBeliefs(b);
        setDerived(d);
        setError(null);
      })
      .catch((e: unknown) => {
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        setLoading(false);
      });
  }, [fetchAll]);

  useEffect(() => {
    let active = true;
    const poll = () => {
      fetchAll()
        .then(({ s, b, d }) => {
          if (!active) return;
          setStatus(s);
          setBeliefs(b);
          setDerived(d);
          setError(null);
        })
        .catch((e: unknown) => {
          if (active) setError(e instanceof Error ? e : new Error(String(e)));
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    };
    poll();
    const id = setInterval(poll, 30_000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [fetchAll]);

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-4">
        <LoadingSpinner />
        <span className="text-sm text-slate-500">Loading metrics…</span>
      </div>
    );
  }

  if (error) {
    return <ErrorBanner error={error} onRetry={retry} />;
  }

  const countByStatus = (s: string) =>
    beliefs?.filter((b) => b.status === s).length ?? 0;

  const conflictCount = derived.filter((d) => d.conflict_flag).length;

  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-5">
      <MetricCard
        label="Latest Beliefs (Base + Derived)"
        value={status?.total_beliefs ?? '—'}
        subtext={`${status?.total_assertions ?? '—'} active assertions`}
      />
      <MetricCard
        label="Current"
        value={countByStatus('CURRENT')}
        subtext="Supported in ledger"
      />
      <MetricCard
        label="Stale"
        value={countByStatus('STALE')}
        subtext="Needs review"
      />
      <MetricCard
        label="Invalidated"
        value={countByStatus('INVALIDATED')}
        subtext="Withdrawn support"
      />
      <MetricCard
        label="Derived Beliefs"
        value={derived.length}
        subtext={
          status?.derived_pending
            ? 'Pending revalidation'
            : `${conflictCount} conflict${conflictCount === 1 ? '' : 's'}`
        }
      />
    </div>
  );
}

'use client';

import { useEffect, useState } from 'react';

import { formatRiTerm } from '@/lib/utils/identifiers';

type Report = {
  project_id: string;
  freshness: string;
  snapshot: {snapshot_sequence: number; snapshot_hash: string; graphify_version: string};
  data: {markdown: string};
};

export default function RepositoryReport({ project }: { project: string }) {
  const [report, setReport] = useState<Report | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const base = '/api/projects/' + project + '/v1/';
    // Concurrent architecture reads can briefly occupy the same project lock.
    // Retry only that condition. A changed snapshot must be explicitly reopened.
    async function request(path: string, init: RequestInit) {
      for (let attempt = 0; ; attempt++) {
        const response = await fetch(base + path, { ...init, signal: controller.signal });
        if (response.ok) return response.json();
        if (response.status !== 409 || attempt >= 2) throw new Error();
        const failure = await response.json();
        if (failure?.detail?.code !== 'project_busy') throw new Error();
        await new Promise(resolve => setTimeout(resolve, 350 * (attempt + 1)));
        controller.signal.throwIfAborted();
      }
    }
    async function load() {
      const { snapshot, project_id } = await request('guide', { cache: 'no-store' });
      if (project_id !== project || !snapshot) throw new Error();
      const { snapshot_hash, snapshot_sequence } = snapshot;
      const data: Report = await request('context', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({kind: 'report', snapshot_hash, snapshot_sequence}),
      });
      if (data.project_id !== project || data.snapshot.snapshot_hash !== snapshot_hash ||
          data.snapshot.snapshot_sequence !== snapshot_sequence) throw new Error();
      if (!controller.signal.aborted) setReport(data);
    }
    void load().catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [project]);

  if (failed) return <p role="alert">Report unavailable. Wait for any project operation to finish, then reload Overview.</p>;
  if (!report) return <p role="status">Reading the indexed repository…</p>;
  return <details className="mt-3 rounded-md border border-slate-400 p-3 text-sm">
    <summary className="cursor-pointer font-semibold">
      Architecture Report · Snapshot {report.snapshot.snapshot_sequence}
    </summary>
    <p className="my-2">Source at load: {report.freshness}. Check Changes before relying on this snapshot.
      Use Explore to follow a link and Knowledge to verify its evidence.</p>
    <pre tabIndex={0} aria-label="Architecture Report" className="max-h-52 overflow-auto whitespace-pre-wrap wrap-anywhere text-xs leading-5">{formatRiTerm(report.data.markdown)}</pre>
  </details>;
}

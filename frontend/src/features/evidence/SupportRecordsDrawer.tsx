'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import type { AssertionModelDto, SupportRecordDto } from '@/lib/api/types';
import { decodeReadableText, formatReadableEvidence, parseSourceLineNumber } from '@/lib/utils/identifiers';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';

interface Props {
  assertion: AssertionModelDto | null;
  onClose: () => void;
}

function SupportRow({
  record,
  calibrated,
}: {
  record: SupportRecordDto;
  calibrated: boolean;
}) {
  const r = record as Record<string, unknown>;
  const rawScore = r['confidence_score'];
  const scoreDisplay =
    !calibrated || rawScore === null || rawScore === undefined || rawScore === 0
      ? 'Uncalibrated (structural)'
      : String(rawScore);

  return (
    <tr className="border-t border-slate-100 text-xs dark:border-slate-800">
      <td className="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300">{String(r['source_file'] ?? '—')}</td>
      <td className="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-300">{String(r['source_location'] ?? '—')}</td>
      <td className="px-3 py-1.5 text-slate-700 dark:text-slate-300">{String(r['confidence_tier'] ?? '—')}</td>
      <td className="px-3 py-1.5 text-slate-500 dark:text-slate-400">{scoreDisplay}</td>
      <td className="px-3 py-1.5 text-slate-700 dark:text-slate-300">{String(r['upstream_origin'] ?? r['origin'] ?? '—')}</td>
    </tr>
  );
}

export default function SupportRecordsDrawer({ assertion, onClose }: Props) {
  const { openSource } = useSourceDrawer();
  useEffect(() => {
    if (!assertion) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [assertion, onClose]);

  if (!assertion) return null;
  const readable = formatReadableEvidence(assertion);
  const directBeliefId = `${assertion.kind}:${assertion.evidence_id}`;

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div
        className="fixed inset-0 bg-black/30"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Assertion provenance detail"
        className="relative z-50 flex h-full w-full max-w-[540px] flex-col overflow-y-auto bg-white shadow-xl dark:bg-slate-900"
      >
        <header className="flex items-center justify-between border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{readable.readableTitle}</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">Assertion &amp; Source Support Provenance</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
            aria-label="Close"
          >
            ✕
          </button>
        </header>

        <div className="flex-1 space-y-5 p-5">
          <div className="flex flex-wrap gap-2">
            <Link
              href={`/knowledge?select=${encodeURIComponent(directBeliefId)}`}
              className="ri-btn-secondary !py-1 !px-2.5 !text-xs text-[var(--color-accent-text)]"
            >
              Trace in Knowledge →
            </Link>
            {assertion.source_file && (
              <button
                type="button"
                onClick={() => {
                  openSource(assertion.source_file, parseSourceLineNumber(assertion.source_locations[0]));
                  onClose();
                }}
                className="ri-btn-secondary !py-1 !px-2.5 !text-xs"
              >
                Open source
              </button>
            )}
            <Link
              href={`/explore?tab=queries&op=explain&name=${encodeURIComponent(readable.shortSubject)}`}
              prefetch={false}
              className="ri-btn-secondary !py-1 !px-2.5 !text-xs"
            >
              Explain in Explore
            </Link>
          </div>

          <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-1.5 text-sm">
            <dt className="text-slate-500 dark:text-slate-400">Evidence ID</dt>
            <dd className="font-mono text-xs text-slate-700 dark:text-slate-300 break-all">{decodeReadableText(assertion.evidence_id)}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Subject</dt>
            <dd className="text-slate-800 dark:text-slate-200">{assertion.label} (<span className="font-mono text-xs">{assertion.subject_id}</span>)</dd>
            <dt className="text-slate-500 dark:text-slate-400">Predicate</dt>
            <dd className="font-mono text-xs text-slate-700 dark:text-slate-300">{assertion.predicate} ({readable.readablePredicate})</dd>
            {assertion.object_id && (
              <>
                <dt className="text-slate-500 dark:text-slate-400">Object</dt>
                <dd className="text-slate-800 dark:text-slate-200">
                  {assertion.object_label || readable.shortObject} (<span className="font-mono text-xs break-all">{assertion.object_id}</span>)
                </dd>
              </>
            )}
            <dt className="text-slate-500 dark:text-slate-400">Source file</dt>
            <dd className="font-mono text-xs text-slate-700 dark:text-slate-300">{assertion.source_file}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Kind / Origin</dt>
            <dd className="text-slate-700 dark:text-slate-300">{assertion.kind} · {assertion.upstream_origin}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Confidence tier</dt>
            <dd className="text-slate-700 dark:text-slate-300">
              {assertion.confidence_tier} ({assertion.confidence_calibrated ? 'calibrated' : 'uncalibrated heuristic'})
            </dd>
          </dl>

          {assertion.context && (
            <div>
              <p className="mb-1 text-xs font-medium text-slate-600 dark:text-slate-300">Context</p>
              <p className="text-sm text-slate-700 dark:text-slate-300">{assertion.context}</p>
            </div>
          )}

          {assertion.source_locations.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-medium text-slate-600 dark:text-slate-300">Source Locations</p>
              <ul className="flex flex-wrap gap-1.5">
                {assertion.source_locations.map((loc, i) => (
                  <li key={i}>
                    {assertion.source_file ? (
                      <Link
                        href={`/?path=${encodeURIComponent(assertion.source_file)}&line=${parseSourceLineNumber(loc)}`}
                        prefetch={false}
                        className="inline-block rounded border border-blue-200 bg-blue-50 px-2 py-0.5 font-mono text-xs text-blue-700 hover:bg-blue-100 dark:border-blue-900 dark:bg-blue-950/50 dark:text-blue-300"
                      >
                        {loc} ↗
                      </Link>
                    ) : (
                      <span className="inline-block rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
                        {loc}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {assertion.support_records.length > 0 && (
            <div>
              <p className="mb-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                Extraction Support Sites ({assertion.support_records.length} site{assertion.support_records.length === 1 ? '' : 's'} in 1 attributed source file)
              </p>
              <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
                <table className="min-w-full divide-y divide-slate-200 text-sm dark:divide-slate-800">
                  <thead className="bg-slate-50 text-xs dark:bg-slate-800/70">
                    <tr>
                      <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Source file</th>
                      <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Location</th>
                      <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Tier</th>
                      <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Calibration Note</th>
                      <th className="px-3 py-2 text-left font-medium text-slate-600 dark:text-slate-300">Origin</th>
                    </tr>
                  </thead>
                  <tbody>
                    {assertion.support_records.map((r, i) => (
                      <SupportRow key={i} record={r} calibrated={assertion.confidence_calibrated} />
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}

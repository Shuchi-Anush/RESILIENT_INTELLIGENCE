'use client';

import { FileCode2, Search } from 'lucide-react';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import StructuralQueryWorkbench from '@/features/code-graph/StructuralQueryWorkbench';
import { fetchProjectSource, fetchProjectSources } from '@/lib/api/client';
import type { ProjectSourceDto, ProjectSourcesDto } from '@/lib/api/types';

function SourceDocument({ projectId, path, line, indexed, onLine }: {
  projectId: string;
  path: string;
  line: number;
  indexed: boolean;
  onLine: (line: number) => void;
}) {
  const [source, setSource] = useState<ProjectSourceDto | null>(null);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    const request = new AbortController();
    fetchProjectSource(projectId, path, line, request.signal)
      .then(setSource)
      .catch((failure: Error) => {
        if (!request.signal.aborted) setError(failure);
      });
    return () => request.abort();
  }, [projectId, path, line]);

  if (error) return <ErrorBanner error={error} />;
  if (!source) return <LoadingSpinner />;
  const first = source.lines[0]?.number ?? 1;
  const last = source.lines.at(-1)?.number ?? 1;

  return (
    <div className="min-w-0 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-all font-mono text-sm">{source.path}</h3>
          <p className="font-mono text-xs text-slate-600 dark:text-slate-300">
            sha256 {source.sha256.slice(0, 16)}… · {source.total_lines} lines
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <span className="text-slate-500 dark:text-slate-400">Managed source copy</span>
          {indexed && (
            <>
              <Link href={'/code-graph?tab=queries&op=outline&name=' + encodeURIComponent(path)} prefetch={false} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
                Symbol outline
              </Link>
              <Link href={'/evidence?source_file=' + encodeURIComponent(path)} prefetch={false} className="font-medium text-blue-700 hover:underline dark:text-blue-300">
                File evidence
              </Link>
            </>
          )}
        </div>
      </div>
      <div tabIndex={0} aria-label="Source code" className="max-h-[440px] overflow-auto rounded-lg border border-slate-200 bg-slate-50 font-mono text-xs leading-6 dark:border-slate-800 dark:bg-slate-950">
        {source.lines.length === 0 ? (
          <p className="p-4 text-slate-500 dark:text-slate-400">This file has no lines.</p>
        ) : (
          source.lines.map(({ number, text }) => (
            <div key={number} className={line > 1 && line === number ? 'flex min-w-max bg-blue-100 dark:bg-blue-950' : 'flex min-w-max'}>
              <span className="w-14 shrink-0 select-none border-r border-slate-200 px-3 text-right text-slate-500 dark:border-slate-800 dark:text-slate-400">{number}</span>
              <code className="whitespace-pre px-3">{text || ' '}</code>
            </div>
          ))
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500 dark:text-slate-400">
        <span>{source.lines.length ? first + '–' + last + ' of ' : ''}{source.total_lines} lines</span>
        <div className="flex gap-3">
          <button type="button" disabled={first <= 1} onClick={() => onLine(Math.max(1, first - 60))} className="text-blue-700 disabled:opacity-40 dark:text-blue-300">Earlier lines</button>
          <button type="button" disabled={last >= source.total_lines} onClick={() => onLine(last + 1)} className="text-blue-700 disabled:opacity-40 dark:text-blue-300">Later lines</button>
        </div>
      </div>
    </div>
  );
}

export default function SourceExplorer({ projectId, initialPath, initialLine, indexed }: {
  projectId: string;
  initialPath?: string;
  initialLine: number;
  indexed: boolean;
}) {
  const [prefix, setPrefix] = useState('');
  const [offset, setOffset] = useState(0);
  const [files, setFiles] = useState<ProjectSourcesDto | null>(null);
  const [selection, setSelection] = useState({ path: initialPath, line: initialLine });
  const [error, setError] = useState<Error | null>(null);
  const [queryOpen, setQueryOpen] = useState(false);

  useEffect(() => {
    const request = new AbortController();
    const delay = window.setTimeout(() => {
      fetchProjectSources(projectId, prefix, offset, request.signal)
        .then((result) => {
          setFiles(result);
          setError(null);
        })
        .catch((failure: Error) => {
          if (!request.signal.aborted) setError(failure);
        });
    }, prefix ? 150 : 0);
    return () => {
      window.clearTimeout(delay);
      request.abort();
    };
  }, [projectId, prefix, offset]);

  const { path, line } = selection;

  return (
    <div className="grid min-w-0 lg:grid-cols-[minmax(200px,270px)_minmax(0,1fr)]">
      <aside className="min-w-0 border-b border-slate-200 p-4 dark:border-slate-800 lg:border-r lg:border-b-0">
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-semibold">Source files</h2>
          {files && <span className="text-xs tabular-nums text-slate-500 dark:text-slate-400">{files.total.toLocaleString()}</span>}
        </div>
        <label className="my-3 flex items-center gap-2 rounded-md border border-slate-300 px-2.5 py-2 text-sm text-slate-600 focus-within:ring-2 focus-within:ring-blue-600 dark:border-slate-700 dark:text-slate-300">
          <Search size={15} aria-hidden />
          <span className="sr-only">Filter files by path prefix</span>
          <input value={prefix} maxLength={260} placeholder="Filter by path…" className="w-full min-w-0 bg-transparent text-slate-900 dark:text-slate-100" onChange={(event) => {
            setPrefix(event.target.value);
            setOffset(0);
          }} />
        </label>
        {error && <ErrorBanner error={error} />}
        {files ? (
          <>
            {files.files.length ? (
              <ul className="max-h-64 space-y-0.5 overflow-y-auto lg:max-h-[454px]">
                {files.files.map((file) => (
                  <li key={file.path}>
                    <button type="button" onClick={() => setSelection({ path: file.path, line: 1 })} aria-pressed={path === file.path}
                      title={file.path} className={path === file.path
                        ? 'flex w-full items-start gap-2 rounded-md bg-blue-50 px-2 py-1.5 text-left text-blue-800 dark:bg-blue-950 dark:text-blue-100'
                        : 'flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'}>
                      <FileCode2 size={14} className="mt-0.5 shrink-0" aria-hidden />
                      <span className="break-all font-mono text-xs">{file.path}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-slate-500 dark:text-slate-400">No files match this prefix.</p>}
            {files.total > files.limit && (
              <div className="mt-3 flex justify-between gap-2 text-xs font-medium text-blue-700 dark:text-blue-300">
                <button type="button" disabled={files.offset <= 0} className="disabled:opacity-40" onClick={() => setOffset(Math.max(0, files.offset - files.limit))}>Previous</button>
                <button type="button" disabled={files.offset + files.limit >= files.total} className="disabled:opacity-40" onClick={() => setOffset(files.offset + files.limit)}>Next</button>
              </div>
            )}
          </>
        ) : !error && <LoadingSpinner />}
      </aside>
      <div className="min-w-0 space-y-4 p-4 sm:p-5">
        {path ? (
          <SourceDocument key={path + ':' + line} projectId={projectId} path={path} line={line} indexed={indexed}
            onLine={(number) => setSelection({ path, line: number })} />
        ) : (
          <div className="flex min-h-48 flex-col items-center justify-center gap-2 text-slate-500 dark:text-slate-400">
            <FileCode2 aria-hidden size={26} strokeWidth={1.4} />
            <p className="text-sm">Select a file to inspect its source.</p>
          </div>
        )}
        {indexed && <details open={queryOpen} onToggle={(event) => setQueryOpen(event.currentTarget.open)} className="rounded-md border border-slate-200 dark:border-slate-800">
          <summary className="cursor-pointer px-3 py-2 text-sm font-medium">Ask graph query or find callers / outline</summary>
          {queryOpen && (
            <div className="p-3">
              <StructuralQueryWorkbench
                key={path ?? 'query'}
                prefillOperation={path ? 'outline' : 'def'}
                prefillName={path}
                onOpenCitation={(targetPath, targetLine) => setSelection({ path: targetPath, line: targetLine })}
              />
            </div>
          )}
        </details>}
      </div>
    </div>
  );
}

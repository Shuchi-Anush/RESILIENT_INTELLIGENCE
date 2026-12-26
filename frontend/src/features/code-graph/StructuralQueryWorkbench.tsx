'use client';

import Link from 'next/link';
import { useState } from 'react';
import { ApiError, postGraphifyQuery } from '@/lib/api/client';
import type {
  GraphifyOperation,
  QueryRequestDto,
  QueryResultDto,
} from '@/lib/api/types';
import { extractSourceCitations } from '@/lib/utils/identifiers';
import ErrorBanner from '@/components/ui/ErrorBanner';
import StatusBadge from '@/components/ui/StatusBadge';

const ALL_OPERATIONS: Array<{
  op: GraphifyOperation;
  label: string;
  desc: string;
  needsName: boolean;
  needsTarget: boolean;
  usesDepth: boolean;
  usesTraversal: boolean;
  usesDirection: boolean;
  usesLimit: boolean;
  usesFile: boolean;
}> = [
  { op: 'query', label: 'query (BFS / DFS)', desc: 'Traverse neighborhood from a symbol or concept up to depth hops', needsName: true, needsTarget: false, usesDepth: true, usesTraversal: true, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'explain', label: 'explain', desc: 'Explain node definition, attributes, and immediate connections', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'affected', label: 'affected', desc: 'Impact blast radius within depth hops of a target node', needsName: true, needsTarget: false, usesDepth: true, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'path', label: 'path', desc: 'Shortest path between source node and target node', needsName: true, needsTarget: true, usesDepth: false, usesTraversal: false, usesDirection: true, usesLimit: false, usesFile: false },
  { op: 'chain', label: 'chain', desc: 'Call chain between caller symbol and target callee', needsName: true, needsTarget: true, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'def', label: 'def', desc: 'Locate symbol definition and source lines', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'callers', label: 'callers', desc: 'Find callers referencing a function or method', needsName: true, needsTarget: false, usesDepth: true, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'callees', label: 'callees', desc: 'Find callees invoked by a function or method', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'importers', label: 'importers', desc: 'List modules importing the named file or symbol', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'tests', label: 'tests', desc: 'Trace test functions covering the named symbol', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'outline', label: 'outline', desc: 'Structural symbol outline of a corpus-relative source file', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: false },
  { op: 'god-nodes', label: 'god-nodes (architectural hubs)', desc: 'Top highest-degree hub symbols in the clustered graph', needsName: false, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: true, usesFile: false },
  { op: 'cycles', label: 'cycles', desc: 'Detect import/call cycles up to limit', needsName: false, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: true, usesFile: false },
  { op: 'section', label: 'section', desc: 'Inspect heading section in a corpus-relative Markdown document', needsName: true, needsTarget: false, usesDepth: false, usesTraversal: false, usesDirection: false, usesLimit: false, usesFile: true },
];

interface Props {
  availableOps?: GraphifyOperation[];
  prefillOperation?: GraphifyOperation | null;
  prefillName?: string | null;
  onStaleDetected?: () => void;
  onOpenCitation?: (path: string, line: number) => void;
}

export default function StructuralQueryWorkbench({
  availableOps,
  prefillOperation,
  prefillName,
  onStaleDetected,
  onOpenCitation,
}: Props) {
  const allowedSet = new Set(availableOps && availableOps.length > 0 ? availableOps : ALL_OPERATIONS.map((x) => x.op));
  const visibleOps = ALL_OPERATIONS.filter((x) => allowedSet.has(x.op));

  const [operation, setOperation] = useState<GraphifyOperation>(prefillOperation ?? 'query');
  const [name, setName] = useState(prefillName ?? '');
  const [target, setTarget] = useState('');
  const [file, setFile] = useState('');
  const [depth, setDepth] = useState(2);
  const [traversal, setTraversal] = useState<'bfs' | 'dfs'>('bfs');
  const [direction, setDirection] = useState<'directed' | 'undirected'>('undirected');
  const [limit, setLimit] = useState(10);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);
  const [result, setResult] = useState<QueryResultDto | null>(null);

  const meta = ALL_OPERATIONS.find((x) => x.op === operation) ?? ALL_OPERATIONS[0]!;

  async function executeQuery(e: React.FormEvent) {
    e.preventDefault();
    if (running) return;
    setRunning(true);
    setError(null);

    const payload: QueryRequestDto = {
      operation,
      depth,
      limit,
    };
    if (meta.needsName) payload.name = name.trim();
    if (meta.needsTarget) payload.target = target.trim();
    if (meta.usesTraversal) payload.traversal = traversal;
    if (meta.usesDirection) payload.direction = direction;
    if (meta.usesFile && file.trim()) payload.file = file.trim();

    try {
      const res = await postGraphifyQuery(payload);
      setResult(res);
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      if (apiErr?.status === 409) onStaleDetected?.();
      setError(err instanceof Error ? err : new Error(String(err)));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="space-y-4">
      <form
        onSubmit={(e) => { void executeQuery(e); }}
        className="rounded-lg border border-slate-200 bg-white p-4 space-y-4 dark:border-slate-800 dark:bg-slate-900"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">
              Structural Query Workbench ({visibleOps.length} Operations)
            </h3>
            <p className="text-xs text-slate-600 dark:text-slate-300">{meta.desc}</p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
          <div className="sm:col-span-3">
            <label htmlFor="sq-op" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
              Operation
            </label>
            <select
              id="sq-op"
              value={operation}
              onChange={(e) => {
                setOperation(e.target.value as GraphifyOperation);
                setError(null);
              }}
              className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              {visibleOps.map((item) => (
                <option key={item.op} value={item.op}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          {meta.needsName && (
            <div className={meta.needsTarget || meta.usesFile ? 'sm:col-span-4' : 'sm:col-span-6'}>
              <label htmlFor="sq-name" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                {operation === 'outline'
                  ? 'Relative file path'
                  : operation === 'section'
                    ? 'Heading / section query'
                    : meta.needsTarget
                      ? 'Source symbol / node'
                      : 'Symbol, label, or module'}
              </label>
              <input
                id="sq-name"
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={
                  operation === 'outline'
                    ? 'e.g. routes/api.py'
                    : operation === 'section'
                      ? 'e.g. Alert Validation'
                      : 'e.g. handle_alert or sample.py'
                }
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
          )}

          {meta.needsTarget && (
            <div className="sm:col-span-3">
              <label htmlFor="sq-target" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Target symbol / node
              </label>
              <input
                id="sq-target"
                type="text"
                required
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder="e.g. verify_token"
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
          )}

          {meta.usesFile && (
            <div className="sm:col-span-3">
              <label htmlFor="sq-file" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Markdown file (.md/.mdx/.qmd)
              </label>
              <input
                id="sq-file"
                type="text"
                required
                value={file}
                onChange={(e) => setFile(e.target.value)}
                placeholder="e.g. docs/runbook.md"
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
          )}

          {meta.usesDepth && (
            <div className="sm:col-span-1">
              <label htmlFor="sq-depth" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Depth
              </label>
              <input
                id="sq-depth"
                type="number"
                min={1}
                max={6}
                value={depth}
                onChange={(e) => setDepth(Math.max(1, Math.min(6, Number(e.target.value) || 2)))}
                className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
          )}

          {meta.usesTraversal && (
            <div className="sm:col-span-2">
              <label htmlFor="sq-trav" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Traversal
              </label>
              <select
                id="sq-trav"
                value={traversal}
                onChange={(e) => setTraversal(e.target.value as 'bfs' | 'dfs')}
                className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              >
                <option value="bfs">BFS (breadth-first)</option>
                <option value="dfs">DFS (depth-first)</option>
              </select>
            </div>
          )}

          {meta.usesDirection && (
            <div className="sm:col-span-2">
              <label htmlFor="sq-dir" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Direction
              </label>
              <select
                id="sq-dir"
                value={direction}
                onChange={(e) => setDirection(e.target.value as 'directed' | 'undirected')}
                className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              >
                <option value="undirected">Undirected</option>
                <option value="directed">Directed</option>
              </select>
            </div>
          )}

          {meta.usesLimit && (
            <div className="sm:col-span-2">
              <label htmlFor="sq-limit" className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1">
                Limit (1–50)
              </label>
              <input
                id="sq-limit"
                type="number"
                min={1}
                max={50}
                value={limit}
                onChange={(e) => setLimit(Math.max(1, Math.min(50, Number(e.target.value) || 10)))}
                className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
              />
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => { setOperation('god-nodes'); setError(null); }}
              className="rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              Preset: architectural hubs
            </button>
            <button
              type="button"
              onClick={() => { setOperation('cycles'); setError(null); }}
              className="rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              Preset: cycles
            </button>
          </div>
          <button
            type="submit"
            disabled={running}
            className="rounded-md bg-blue-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {running ? 'Executing Query…' : `Run ${operation}`}
          </button>
        </div>
      </form>

      {error && <ErrorBanner error={error} />}

      {result && (
        <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-semibold text-slate-800 dark:text-slate-100">
                {result.operation}
              </span>
              <StatusBadge status={result.outcome} />
              <span className="text-xs text-slate-500 dark:text-slate-400">
                exit {result.native_exit_code} · snapshot s{result.snapshot.snapshot_sequence} ({result.snapshot.representation})
              </span>
              {result.truncated && (
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                  TRUNCATED
                </span>
              )}
            </div>
            <span className="font-mono text-[11px] text-slate-400">
              graph {result.snapshot.graph_sha256.slice(0, 12)}
            </span>
          </div>

          {(() => {
            const targetFile =
              result.document?.source_file ??
              (result.operation === 'outline' && name.trim() && !name.includes('..') && !name.startsWith('/')
                ? name.trim()
                : null);
            if (!targetFile) return null;
            return (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-mono text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
                <span>
                  Document: {targetFile}
                  {result.document ? ` · sha256 ${result.document.sha256.slice(0, 16)}…` : ''}
                </span>
                {!onOpenCitation && (
                  <Link
                    href={`/?path=${encodeURIComponent(targetFile)}&line=1`}
                    prefetch={false}
                    className="font-sans text-xs font-medium text-blue-700 hover:underline dark:text-blue-300"
                  >
                    Open in Source →
                  </Link>
                )}
              </div>
            );
          })()}

          {(() => {
            const citations = extractSourceCitations(result.text);
            if (!citations.length) return null;
            return (
              <div className="flex flex-wrap items-center gap-1.5 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs dark:border-slate-800 dark:bg-slate-950/60">
                <span className="font-medium text-slate-600 dark:text-slate-300 mr-1">Cited source locations:</span>
                {citations.map((c) =>
                  onOpenCitation ? (
                    <button
                      key={c.label}
                      type="button"
                      onClick={() => onOpenCitation(c.path, c.line)}
                      className="rounded border border-blue-200 bg-blue-50 px-2 py-0.5 font-mono text-[11px] text-blue-700 hover:bg-blue-100 dark:border-blue-900 dark:bg-blue-950/50 dark:text-blue-300"
                    >
                      {c.label}
                    </button>
                  ) : (
                    <span key={c.label} className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 font-mono text-[11px] dark:border-slate-700 dark:bg-slate-900">
                      <Link
                        href={`/?path=${encodeURIComponent(c.path)}&line=${c.line}`}
                        prefetch={false}
                        className="text-blue-700 hover:underline dark:text-blue-300"
                      >
                        {c.label}
                      </Link>
                      <span className="text-slate-300 dark:text-slate-600">·</span>
                      <Link
                        href={`/evidence?source_file=${encodeURIComponent(c.path)}`}
                        prefetch={false}
                        className="text-slate-600 hover:underline dark:text-slate-300"
                      >
                        evidence
                      </Link>
                    </span>
                  ),
                )}
              </div>
            );
          })()}

          <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-md border border-slate-200 bg-slate-50 p-3 font-mono text-xs leading-relaxed text-slate-800 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200">
            {result.text || '(empty output)'}
          </pre>
        </div>
      )}
    </div>
  );
}

import CodeGraphExplorer from '@/features/code-graph/CodeGraphExplorer';
import type { GraphifyOperation } from '@/lib/api/types';

const VALID_OPS = new Set<GraphifyOperation>([
  'query', 'explain', 'path', 'affected', 'def', 'callers', 'callees',
  'chain', 'importers', 'tests', 'outline', 'god-nodes', 'cycles', 'section',
]);

export default async function ExplorePage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string; op?: string; name?: string }>;
}) {
  const qs = await searchParams;
  const initialOp = qs.op && VALID_OPS.has(qs.op as GraphifyOperation) ? (qs.op as GraphifyOperation) : undefined;
  const initialTab =
    qs.tab === 'architecture'
      ? 'architecture'
      : qs.tab === 'tree'
        ? 'tree'
        : qs.tab === 'callflow'
          ? 'callflow'
          : qs.tab === 'queries' || initialOp
            ? 'queries'
            : 'canvas';
  const initialName = typeof qs.name === 'string' && qs.name.trim() ? qs.name.trim() : undefined;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Explore
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Interactive code graph, file tree, call flow, structural queries, and architecture report.
        </p>
      </div>
      <CodeGraphExplorer initialTab={initialTab} initialOp={initialOp} initialName={initialName} />
    </div>
  );
}

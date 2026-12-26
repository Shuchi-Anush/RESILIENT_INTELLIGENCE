import ExportsWorkspace from '@/features/exports/ExportsWorkspace';

export default function ExportsPage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Exports
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Generate and download snapshot-bound offline HTML, Canvas, diagrams, GraphML, Cypher, Wiki bundles, and architecture reports.
        </p>
      </div>
      <ExportsWorkspace />
    </div>
  );
}

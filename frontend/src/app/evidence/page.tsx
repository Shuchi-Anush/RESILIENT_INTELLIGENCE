import AssertionTable from '@/features/evidence/AssertionTable';

export const dynamic = 'force-dynamic';

export default async function EvidencePage({
  searchParams,
}: {
  searchParams?: Promise<{ source_file?: string }>;
}) {
  const sp = searchParams ? await searchParams : {};
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Evidence
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Source-grounded facts extracted from your repository. Select any row to inspect supporting occurrences and linked beliefs.
        </p>
      </div>
      <AssertionTable initialSourceFile={sp.source_file ?? ''} />
    </div>
  );
}

import { cookies } from 'next/headers';
import ResearchComparisonView from '@/features/research/ResearchComparisonView';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export default async function ResearchPage() {
  const jar = await cookies();
  const projectId = readProjectId(jar.get(PROJECT_COOKIE)?.value);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Research Lab
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Compare targeted dependency revalidation against exhaustive full evaluation over committed snapshots.
        </p>
      </div>
      <ResearchComparisonView projectId={projectId} />
    </div>
  );
}

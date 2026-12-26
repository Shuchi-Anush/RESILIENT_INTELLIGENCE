import { cookies } from 'next/headers';
import WikiWorkspace from '@/features/wiki/WikiWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export const dynamic = 'force-dynamic';

export default async function WikiPage() {
  const jar = await cookies();
  const projectId = readProjectId(jar.get(PROJECT_COOKIE)?.value);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Repository Wiki
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Snapshot-bound module documentation and the Architecture Report generated directly from your indexed repository.
        </p>
      </div>
      <WikiWorkspace key={projectId} projectId={projectId} />
    </div>
  );
}

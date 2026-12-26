import { cookies } from 'next/headers';
import ChangesWorkspace from '@/features/changes/ChangesWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export const dynamic = 'force-dynamic';

export default async function ChangesPage() {
  const jar = await cookies();
  const projectId = readProjectId(jar.get(PROJECT_COOKIE)?.value);
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-[1.75rem] sm:text-[1.875rem] font-semibold leading-[1.15] text-slate-900 dark:text-slate-100">
          Changes
        </h1>
        <p className="mt-1 max-w-[65ch] text-[15px] text-slate-600 dark:text-slate-300">
          Detect source edits, review unified diffs, preview affected beliefs, and run targeted revalidation.
        </p>
      </div>
      <ChangesWorkspace key={projectId} projectId={projectId} />
    </div>
  );
}

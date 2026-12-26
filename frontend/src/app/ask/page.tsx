import { cookies } from 'next/headers';
import AskWorkspace from '@/features/ask/AskWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export const dynamic = 'force-dynamic';

export default async function AskPage({
  searchParams,
}: {
  searchParams?: Promise<{ q?: string }>;
}) {
  const jar = await cookies();
  const projectId = readProjectId(jar.get(PROJECT_COOKIE)?.value);
  const sp = searchParams ? await searchParams : {};
  const initialQuestion = typeof sp.q === 'string' ? sp.q : '';

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Ask RI
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Grounded repository answers backed by verified source citations and explicit uncertainty handling.
        </p>
      </div>
      <AskWorkspace projectId={projectId} initialQuestion={initialQuestion} />
    </div>
  );
}

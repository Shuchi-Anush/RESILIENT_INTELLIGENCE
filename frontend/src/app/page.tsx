import { cookies } from 'next/headers';
import ProjectWorkspace from '@/features/projects/ProjectWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export default async function HomePage({ searchParams }: {
  searchParams: Promise<{ view?: string; path?: string; line?: string }>;
}) {
  const [query, jar] = await Promise.all([searchParams, cookies()]);
  const requestedLine = Number(query.line ?? 1);
  return <ProjectWorkspace
    initialProjectId={readProjectId(jar.get(PROJECT_COOKIE)?.value)}
    changesView={query.view === 'changes'}
    initialPath={typeof query.path === 'string' ? query.path : undefined}
    initialLine={Number.isSafeInteger(requestedLine) && requestedLine > 0 ? requestedLine : 1}
  />;
}

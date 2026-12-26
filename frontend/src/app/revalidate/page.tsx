import { cookies } from 'next/headers';
import RevalidationWorkspace from '@/features/revalidation/RevalidationWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export default async function RevalidatePage() {
  const jar = await cookies();
  return <RevalidationWorkspace projectId={readProjectId(jar.get(PROJECT_COOKIE)?.value)} />;
}

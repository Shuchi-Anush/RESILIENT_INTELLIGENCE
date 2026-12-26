import { cookies } from 'next/headers';
import SettingsAboutWorkspace from '@/features/diagnostics/SettingsAboutWorkspace';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export const dynamic = 'force-dynamic';

export default async function SettingsPage() {
  const jar = await cookies();
  const projectId = readProjectId(jar.get(PROJECT_COOKIE)?.value);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Settings
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Local AI inference controls, browser preferences, and About RI software notices.
        </p>
      </div>
      <SettingsAboutWorkspace initialProjectId={projectId} />
    </div>
  );
}

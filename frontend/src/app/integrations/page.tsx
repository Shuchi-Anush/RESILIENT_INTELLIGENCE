import CapabilitiesWorkspace from '@/features/integrations/CapabilitiesWorkspace';
import { cookies } from 'next/headers';
import { PROJECT_COOKIE, readProjectId } from '@/lib/api/projectScope';

export default async function IntegrationsPage() {
  const jar = await cookies();
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          Integrations
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Live capability availability, optional local AI, file previews, and agent integration setup.
        </p>
      </div>
      <CapabilitiesWorkspace projectId={readProjectId(jar.get(PROJECT_COOKIE)?.value)} />
    </div>
  );
}

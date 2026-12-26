import { version } from '../../../package.json';
import BackendStorageCard from '@/features/diagnostics/BackendStorageCard';

export default function DiagnosticsPage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">Diagnostics</h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          RESILIENT INTELLIGENCE {version} · Workspace health, snapshot freshness, persistence, resources, and recovery guidance.
        </p>
      </div>
      <BackendStorageCard />
    </div>
  );
}

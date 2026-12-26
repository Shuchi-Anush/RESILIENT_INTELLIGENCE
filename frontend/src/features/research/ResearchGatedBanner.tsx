import { FlaskConical } from 'lucide-react';

export default function ResearchGatedBanner() {
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 px-6 py-10 text-center space-y-4">
      <div className="flex justify-center text-slate-300">
        <FlaskConical size={48} strokeWidth={1.5} />
      </div>
      <p className="text-base font-medium text-slate-600">Research Comparison — Not Yet Available</p>
      <p className="mx-auto max-w-xl text-sm text-slate-600 dark:text-slate-300">
        Targeted vs. full comparison data is not yet available from the active backend. Once enabled, this view displays precision, recall, avoided-work percentage, and separated stage latencies. No simulated data is shown.
      </p>
    </div>
  );
}

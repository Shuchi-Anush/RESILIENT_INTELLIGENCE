import AcademyWorkspace from '@/features/academy/AcademyWorkspace';

export default function AcademyPage() {
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-100">
          RI Academy
        </h1>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Optional hands-on guide to understanding repositories, tracing evidence and beliefs, reviewing changes, and verifying targeted revalidation.
        </p>
      </div>
      <AcademyWorkspace />
    </div>
  );
}

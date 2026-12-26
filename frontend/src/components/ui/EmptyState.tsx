interface EmptyStateProps {
  icon?: React.ReactNode;
  heading: string;
  body?: string;
}

export default function EmptyState({ icon, heading, body }: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-slate-200 bg-slate-50/50 py-14 px-6 text-center dark:border-slate-800 dark:bg-slate-900/40">
      {icon && <div className="text-slate-300 dark:text-slate-600">{icon}</div>}
      <p className="text-base font-medium text-slate-700 dark:text-slate-200">{heading}</p>
      {body && <p className="max-w-md text-sm text-slate-500 dark:text-slate-400">{body}</p>}
    </div>
  );
}

interface StatusBadgeProps {
  status: string;
}

function getStatusClasses(status: string): string {
  const upper = status.trim().toUpperCase();
    if (
      upper === 'CURRENT' ||
      upper === 'SNAPSHOT CURRENT' ||
      upper === 'ONLINE' ||
      upper === 'WATCHING' ||
      upper === 'SUPPORTED_VALID' ||
      upper === 'AVAILABLE' ||
      upper === 'REDIS' ||
      upper === 'OK' ||
      upper === 'VERIFIED_PREVIEW' ||
      upper === 'READY' ||
      upper === 'OFFLINE READY'
    ) {
    return 'bg-emerald-50 text-emerald-800 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800';
  }
  if (
    upper === 'STALE' ||
    upper === 'CHANGED' ||
    upper === 'SOURCE CHANGED' ||
    upper === 'HISTORICAL' ||
    upper === 'DEGRADED' ||
    upper === 'NEEDS_REVIEW_PARTIAL' ||
    upper === 'PROVISIONALLY_UNRESOLVED' ||
    upper === 'PENDING' ||
    upper === 'DEBOUNCING' ||
    upper === 'REFRESHING' ||
    upper === 'UNAVAILABLE_FALLBACK' ||
    upper === 'AMBIGUOUS' ||
    upper === 'MISMATCH' ||
    upper === 'UNINITIALIZED' ||
    upper === 'NOT_GENERATED' ||
    upper === 'REQUIRES INTERNET'
  ) {
    return 'bg-amber-50 text-amber-800 border border-amber-200 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800';
  }
  if (
    upper === 'INVALIDATED' ||
    upper === 'CONTRADICTED_CONFLICT' ||
    upper === 'UNSUPPORTED_WITHDRAWN' ||
    upper === 'ERROR' ||
    upper === 'OFFLINE' ||
    upper === 'NOT_FOUND' ||
    upper === 'NO_PATH'
  ) {
    return 'bg-red-50 text-red-800 border border-red-200 dark:bg-red-950/60 dark:text-red-300 dark:border-red-800';
  }
  if (
    upper === 'UNKNOWN' ||
    upper === 'NO GIT' ||
    upper === 'OPTIONAL' ||
    upper === 'NOT RUNNING' ||
    upper === 'STOPPED' ||
    upper === 'WATCHER STOPPED' ||
    upper === 'NO-OP CONTROL' ||
    upper === 'UNAVAILABLE'
  ) {
    return 'bg-slate-100 text-slate-800 border border-slate-300 dark:bg-slate-800 dark:text-slate-200 dark:border-slate-700';
  }
  return 'bg-slate-100 text-slate-700 border border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700';
}

export default function StatusBadge({ status }: StatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${getStatusClasses(status)}`}
    >
      {status}
    </span>
  );
}

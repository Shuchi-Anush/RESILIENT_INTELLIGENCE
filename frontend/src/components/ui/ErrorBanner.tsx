import { ApiError } from '@/lib/api/client';
import { formatApiErrorMessage } from '@/lib/utils/identifiers';

interface ErrorBannerProps {
  error: Error | ApiError | null;
  onRetry?: () => void;
}

export default function ErrorBanner({ error, onRetry }: ErrorBannerProps) {
  if (!error) return null;

  const isApi = error instanceof ApiError;
  const formatted = isApi
    ? formatApiErrorMessage(error.status, error.detail, error.errorCode)
    : { summary: error.message, technical: '' };

  return (
    <div
      role="alert"
      className="flex flex-wrap items-start gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/50 dark:text-red-200"
    >
      <div className="flex-1 space-y-1.5">
        <p className="font-medium">{formatted.summary}</p>
        {isApi && (formatted.technical || error.validationIssues.length > 0) && (
          <details className="text-xs text-red-700 dark:text-red-300">
            <summary className="cursor-pointer select-none hover:underline">Technical details</summary>
            <p className="mt-1 font-mono break-all">{formatted.technical}</p>
            {error.validationIssues.length > 0 && (
              <ul className="mt-1 list-disc pl-4 font-mono">
                {error.validationIssues.map((iss, idx) => (
                  <li key={idx}>
                    [{iss.loc.join('.')}] {iss.msg} ({iss.type})
                  </li>
                ))}
              </ul>
            )}
          </details>
        )}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="shrink-0 rounded border border-red-300 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 dark:border-red-800 dark:bg-slate-900 dark:text-red-300 dark:hover:bg-slate-800"
        >
          Retry
        </button>
      )}
    </div>
  );
}

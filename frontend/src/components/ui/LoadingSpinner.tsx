export default function LoadingSpinner() {
  return (
    <div
      aria-label="Loading"
      role="status"
      className="inline-block h-6 w-6 animate-spin rounded-full border-2 border-slate-200 border-t-blue-500"
    />
  );
}

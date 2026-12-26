import Link from 'next/link';
import InteractiveDagCanvas from '@/features/dependencies/InteractiveDagCanvas';

export default function KnowledgePage() {
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-1">
          <h1 className="text-[1.75rem] sm:text-[1.875rem] font-semibold leading-[1.15] text-slate-900 dark:text-slate-100">
            Knowledge
          </h1>
          <p className="max-w-[66ch] text-[15px] text-slate-600 dark:text-slate-300">
            Trace source-grounded evidence assertions into current and derived beliefs—separate from the structural code graph.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link href="/evidence" prefetch={false} className="ri-btn-secondary !text-xs">
            Evidence table
          </Link>
          <Link href="/revalidate" prefetch={false} className="ri-btn-secondary !text-xs">
            Preview changes
          </Link>
          <Link href="/revalidate#derived-rules" prefetch={false} className="ri-btn-primary !text-xs">
            + Create rule
          </Link>
        </div>
      </div>
      <InteractiveDagCanvas />
    </div>
  );
}

import StatusBadge from '@/components/ui/StatusBadge';
import {
  resolveDerivedDisplayStatus,
  type DerivedStatusKind,
} from '@/components/ui/derivedStatusDisplay';

interface DerivedStatusCellProps {
  kind: DerivedStatusKind;
  storedStatus: string;
  pending: boolean;
}

export default function DerivedStatusCell({
  kind,
  storedStatus,
  pending,
}: DerivedStatusCellProps) {
  const { effectiveBadge, priorLabel } = resolveDerivedDisplayStatus(
    kind,
    storedStatus,
    pending,
  );

  if (!priorLabel) {
    return <StatusBadge status={effectiveBadge} />;
  }

  return (
    <div className="flex flex-col items-start gap-1">
      <StatusBadge status={effectiveBadge} />
      <span className="text-[11px] leading-tight text-slate-500 dark:text-slate-400">
        {priorLabel}
      </span>
    </div>
  );
}

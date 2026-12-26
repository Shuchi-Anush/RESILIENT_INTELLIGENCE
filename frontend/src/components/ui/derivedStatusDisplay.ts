export type DerivedStatusKind = 'storage' | 'research';

export interface ResolvedDerivedStatusDisplay {
  effectiveBadge: string;
  priorLabel: string | null;
}

/**
 * Resolve presentation-only badge state for derived beliefs so effective pending
 * or stale status always takes precedence over cached stored CURRENT / SUPPORTED_VALID.
 * Non-pending beliefs render identically to their raw backend status.
 */
export function resolveDerivedDisplayStatus(
  kind: DerivedStatusKind,
  storedStatus: string,
  pendingRevalidation: boolean,
): ResolvedDerivedStatusDisplay {
  const normalized = storedStatus.trim().toUpperCase();
  if (!pendingRevalidation) {
    return { effectiveBadge: storedStatus, priorLabel: null };
  }

  if (kind === 'storage') {
    if (normalized === 'INVALIDATED') {
      return {
        effectiveBadge: 'INVALIDATED',
        priorLabel: `Prior stored: ${storedStatus}`,
      };
    }
    return {
      effectiveBadge: 'STALE',
      priorLabel: storedStatus ? `Prior stored: ${storedStatus}` : null,
    };
  }

  if (
    normalized === 'UNSUPPORTED_WITHDRAWN' ||
    normalized === 'CONTRADICTED_CONFLICT'
  ) {
    return {
      effectiveBadge: storedStatus,
      priorLabel: 'Awaiting revalidation',
    };
  }

  return {
    effectiveBadge: 'PENDING',
    priorLabel: storedStatus ? `Prior state: ${storedStatus}` : null,
  };
}

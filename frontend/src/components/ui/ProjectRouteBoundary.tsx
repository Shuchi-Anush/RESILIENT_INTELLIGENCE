'use client';

import { usePathname } from 'next/navigation';
import { useSyncExternalStore } from 'react';
import { readBrowserProjectId, subscribeProjectChange } from '@/lib/api/projectScope';

export default function ProjectRouteBoundary({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const projectId = useSyncExternalStore(
    subscribeProjectChange,
    readBrowserProjectId,
    () => undefined,
  );
  // Keep / interactive while remounting repository-scoped sub-workspaces on project switch.
  const scopeKey = pathname === '/' ? 'projects-home' : `scope:${projectId ?? 'single-corpus'}`;
  return <div key={scopeKey}>{children}</div>;
}

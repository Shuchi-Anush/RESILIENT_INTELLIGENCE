'use client';

import { useState, useEffect, useRef } from 'react';

export interface FilterValues {
  sourceFile: string;
  kind: string;
  search: string;
  tier: string;
}

interface Props {
  initialSourceFile?: string;
  availableKinds: string[];
  availableTiers: string[];
  onFilter: (values: FilterValues) => void;
}

export default function AssertionFilterBar({
  initialSourceFile = '',
  availableKinds,
  availableTiers,
  onFilter,
}: Props) {
  const [sourceFile, setSourceFile] = useState(initialSourceFile);
  const [kind, setKind] = useState('');
  const [search, setSearch] = useState('');
  const [tier, setTier] = useState('');
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      onFilter({ sourceFile, kind, search, tier });
    }, 200);
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [sourceFile, kind, search, tier, onFilter]);

  return (
    <div className="flex flex-wrap gap-3">
      <input
        type="text"
        placeholder="Search symbol, predicate, ID…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        aria-label="Search assertions"
        className="w-60 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
      />
      <input
        type="text"
        placeholder="Filter by source file…"
        value={sourceFile}
        onChange={(e) => setSourceFile(e.target.value)}
        aria-label="Filter by source file"
        className="w-56 rounded-md border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
      />
      <select
        value={kind}
        onChange={(e) => setKind(e.target.value)}
        aria-label="Filter by kind"
        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
      >
        <option value="">All kinds</option>
        {availableKinds.map((k) => (
          <option key={k} value={k}>{k}</option>
        ))}
      </select>
      <select
        value={tier}
        onChange={(e) => setTier(e.target.value)}
        aria-label="Filter by confidence tier"
        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
      >
        <option value="">All tiers</option>
        {availableTiers.map((t) => (
          <option key={t} value={t}>{t}</option>
        ))}
      </select>
    </div>
  );
}

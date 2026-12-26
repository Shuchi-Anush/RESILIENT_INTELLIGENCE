'use client';

import Link from 'next/link';
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { ArrowUpRight, FileCode2, X } from 'lucide-react';
import { fetchProjectSource } from '@/lib/api/client';
import { readBrowserProjectId } from '@/lib/api/projectScope';
import type { ProjectSourceDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';

interface DrawerTarget {
  path: string;
  line: number;
  projectId?: string;
}

interface SourceDrawerContextValue {
  openSource: (path: string, line?: number, projectId?: string) => void;
  closeSource: () => void;
  isOpen: boolean;
}

const SourceDrawerContext = createContext<SourceDrawerContextValue>({
  openSource: () => {},
  closeSource: () => {},
  isOpen: false,
});

export function useSourceDrawer(): SourceDrawerContextValue {
  return useContext(SourceDrawerContext);
}

export function SourceDrawerProvider({ children }: { children: React.ReactNode }) {
  const [target, setTarget] = useState<DrawerTarget | null>(null);
  const [result, setResult] = useState<{ key: string; source: ProjectSourceDto | null; error: Error | null } | null>(null);
  const dialogRef = useRef<HTMLElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);

  const targetKey = target?.projectId ? `${target.projectId}:${target.path}:${target.line}` : null;
  const loading = Boolean(targetKey && result?.key !== targetKey);
  const source = targetKey && result?.key === targetKey ? result.source : null;
  const error = targetKey && result?.key === targetKey ? result.error : null;

  const openSource = useCallback((rawPath: string, line = 1, projectId?: string) => {
    const cleanPath = (() => {
      try {
        return decodeURIComponent(rawPath);
      } catch {
        return rawPath;
      }
    })().trim();
    if (!cleanPath) return;
    const pid = projectId ?? readBrowserProjectId();
    if (!pid) return;
    if (document.activeElement instanceof HTMLElement && !dialogRef.current?.contains(document.activeElement)) {
      openerRef.current = document.activeElement;
    }
    setTarget({ path: cleanPath, line: Math.max(1, Math.floor(line) || 1), projectId: pid });
  }, []);

  const closeSource = useCallback(() => {
    const opener = openerRef.current;
    openerRef.current = null;
    setTarget(null);
    setResult(null);
    if (opener && opener.isConnected) {
      window.requestAnimationFrame(() => opener.focus());
    }
  }, []);

  useEffect(() => {
    if (!target?.projectId || !targetKey) return;
    const ctrl = new AbortController();
    fetchProjectSource(target.projectId, target.path, target.line, ctrl.signal)
      .then((res) => {
        if (!ctrl.signal.aborted) setResult({ key: targetKey, source: res, error: null });
      })
      .catch((err: unknown) => {
        if (!ctrl.signal.aborted) {
          setResult({
            key: targetKey,
            source: null,
            error: err instanceof Error ? err : new Error(String(err)),
          });
        }
      });
    return () => ctrl.abort();
  }, [target, targetKey]);

  useEffect(() => {
    if (!target) return;
    const raf = window.requestAnimationFrame(() => {
      closeBtnRef.current?.focus();
    });
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        closeSource();
        return;
      }
      if (ev.key === 'Tab' && dialogRef.current) {
        const focusables = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'a[href], button:not([disabled]), summary, input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        ).filter((el) => el.offsetParent !== null);
        if (focusables.length === 0) return;
        const firstEl = focusables[0]!;
        const lastEl = focusables[focusables.length - 1]!;
        if (ev.shiftKey) {
          if (document.activeElement === firstEl || !dialogRef.current.contains(document.activeElement)) {
            ev.preventDefault();
            lastEl.focus();
          }
        } else if (document.activeElement === lastEl || !dialogRef.current.contains(document.activeElement)) {
          ev.preventDefault();
          firstEl.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('keydown', onKey);
    };
  }, [target, closeSource]);

  const first = source?.lines[0]?.number ?? 1;
  const last = source?.lines.at(-1)?.number ?? 1;

  return (
    <SourceDrawerContext.Provider value={{ openSource, closeSource, isOpen: Boolean(target) }}>
      {children}
      {target && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div
            aria-hidden="true"
            onClick={closeSource}
            className="fixed inset-0 bg-slate-950/35 backdrop-blur-[1px]"
          />
          <aside
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-label={`Source reader: ${target.path}`}
            className="relative z-10 flex h-full w-full max-w-[780px] flex-col bg-white shadow-2xl dark:bg-[#0f172a]"
          >
            <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
              <div className="min-w-0 flex items-center gap-2.5">
                <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-300">
                  <FileCode2 size={16} aria-hidden />
                </span>
                <div className="min-w-0">
                  <h2 className="truncate font-mono text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {target.path}
                    {target.line > 1 ? `:${target.line}` : ''}
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {source
                      ? `${source.total_lines} lines · managed indexed snapshot copy · verified bytes`
                      : 'Loading committed source bytes…'}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Link
                  href={`/evidence?source_file=${encodeURIComponent(target.path)}`}
                  prefetch={false}
                  onClick={closeSource}
                  className="ri-btn-secondary !py-1.5 !text-xs"
                >
                  File evidence
                </Link>
                <Link
                  href={`/explore?tab=queries&op=outline&name=${encodeURIComponent(target.path)}`}
                  prefetch={false}
                  onClick={closeSource}
                  className="ri-btn-secondary !py-1.5 !text-xs"
                >
                  Outline <ArrowUpRight size={13} aria-hidden />
                </Link>
                <button
                  ref={closeBtnRef}
                  type="button"
                  onClick={closeSource}
                  aria-label="Close source reader"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-md text-slate-500 hover:bg-slate-100 hover:text-slate-900 focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100"
                >
                  <X size={16} />
                </button>
              </div>
            </header>

            <div className="flex-1 overflow-auto bg-[#f8f9fb] dark:bg-[#0b101b]">
              {loading && (
                <div className="flex items-center gap-2 p-6 text-sm text-slate-600 dark:text-slate-300">
                  <LoadingSpinner /> Reading source lines…
                </div>
              )}
              {!loading && error && (
                <div className="p-5">
                  <ErrorBanner error={error} />
                </div>
              )}
              {!loading && source && (
                <div className="font-mono text-[12.5px] leading-[1.65]">
                  {source.lines.length === 0 ? (
                    <p className="p-6 font-sans text-sm text-slate-500">This file has no lines.</p>
                  ) : (
                    source.lines.map(({ number, text }) => {
                      const active = target.line > 1 && number === target.line;
                      return (
                        <div
                          key={number}
                          className={
                            active
                              ? 'flex min-w-max bg-blue-100/80 ring-1 ring-inset ring-blue-300/60 dark:bg-blue-950/70 dark:ring-blue-700/50'
                              : 'flex min-w-max hover:bg-slate-200/40 dark:hover:bg-slate-800/40'
                          }
                        >
                          <span className="w-14 shrink-0 select-none px-3 text-right tabular-nums text-slate-400 dark:text-slate-500">
                            {number}
                          </span>
                          <code className="whitespace-pre px-3 text-slate-800 dark:text-slate-200">
                            {text || ' '}
                          </code>
                        </div>
                      );
                    })
                  )}
                </div>
              )}
            </div>

            {source && (
              <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-white px-5 py-2.5 text-xs text-slate-600 dark:border-slate-800 dark:bg-[#0f172a] dark:text-slate-300">
                <span className="tabular-nums">
                  Lines {first}–{last} of {source.total_lines}
                </span>
                <details className="text-[11px] text-slate-500 dark:text-slate-400">
                  <summary className="cursor-pointer select-none hover:underline">Integrity hash</summary>
                  <span className="font-mono">sha256 {source.sha256}</span>
                </details>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={first <= 1}
                    onClick={() => setTarget((t) => (t ? { ...t, line: Math.max(1, first - 60) } : null))}
                    className="ri-btn-ghost !py-1 !text-xs disabled:opacity-40"
                  >
                    Earlier lines
                  </button>
                  <button
                    type="button"
                    disabled={last >= source.total_lines}
                    onClick={() => setTarget((t) => (t ? { ...t, line: last + 1 } : null))}
                    className="ri-btn-ghost !py-1 !text-xs disabled:opacity-40"
                  >
                    Later lines
                  </button>
                </div>
              </footer>
            )}
          </aside>
        </div>
      )}
    </SourceDrawerContext.Provider>
  );
}

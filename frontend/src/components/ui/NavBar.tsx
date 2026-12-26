'use client';

import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { ChevronDown, FolderGit2, Menu, Moon, Sun, X } from 'lucide-react';
import { fetchProjects } from '@/lib/api/client';
import {
  readBrowserProjectId,
  subscribeProjectChange,
  writeBrowserProjectId,
} from '@/lib/api/projectScope';
import type { ProjectDto } from '@/lib/api/types';

// 5 primary journey spaces reflecting the human mental model:
// Import/Orient (Overview) → Explore → Ask → Knowledge → Changes
const primaryLinks = [
  { href: '/', label: 'Overview', aliases: ['/overview'] },
  { href: '/explore', label: 'Explore', aliases: ['/code-graph'] },
  { href: '/ask', label: 'Ask RI', aliases: [] as string[] },
  { href: '/knowledge', label: 'Knowledge', aliases: ['/dependencies'] },
  { href: '/changes', label: 'Changes', aliases: [] as string[] },
];

const workspaceGroups = [
  {
    heading: 'Evidence & History',
    items: [
      { href: '/evidence', label: 'Evidence Table', aliases: [] as string[] },
      { href: '/timeline', label: 'Timeline', aliases: ['/history'] },
      { href: '/research', label: 'Research Lab', aliases: [] as string[] },
      { href: '/wiki', label: 'Repository Wiki', aliases: [] as string[] },
      { href: '/revalidate', label: 'Rules & Preview', aliases: [] as string[] },
    ],
  },
  {
    heading: 'Learn & Share',
    items: [
      { href: '/academy', label: 'RI Academy', aliases: [] as string[] },
      { href: '/exports', label: 'Exports', aliases: [] as string[] },
    ],
  },
  {
    heading: 'System',
    items: [
      { href: '/integrations', label: 'Integrations & Agent', aliases: [] as string[] },
      { href: '/diagnostics', label: 'Diagnostics', aliases: [] as string[] },
      { href: '/settings', label: 'Settings & About RI', aliases: [] as string[] },
    ],
  },
];

const allMoreItems = workspaceGroups.flatMap((g) => g.items);

function subscribeTheme(callback: () => void): () => void {
  window.addEventListener('storage', callback);
  window.addEventListener('ri-theme-change', callback);
  return () => {
    window.removeEventListener('storage', callback);
    window.removeEventListener('ri-theme-change', callback);
  };
}

function loadTheme(): boolean {
  try {
    return localStorage.getItem('ri-theme') === 'dark';
  } catch {
    return false;
  }
}

export default function NavBar() {
  const pathname = usePathname();
  const router = useRouter();
  const dark = useSyncExternalStore(subscribeTheme, loadTheme, () => false);
  const activeProjectId = useSyncExternalStore(
    subscribeProjectChange,
    readBrowserProjectId,
    () => undefined,
  );
  const [projects, setProjects] = useState<ProjectDto[]>([]);
  const [moreOpen, setMoreOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
  }, [dark]);

  useEffect(() => {
    let active = true;
    const load = () => {
      fetchProjects()
        .then((res) => {
          if (active) setProjects(res.projects);
        })
        .catch(() => {
          // Single-corpus fallback when project registry route is absent.
        });
    };
    load();
    const unsub = subscribeProjectChange(load);
    return () => {
      active = false;
      unsub();
    };
  }, [pathname]);

  useEffect(() => {
    if (!moreOpen) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setMoreOpen(false);
    };
    const onClick = (ev: MouseEvent) => {
      if (moreRef.current && !moreRef.current.contains(ev.target as Node)) {
        setMoreOpen(false);
      }
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onClick);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onClick);
    };
  }, [moreOpen]);

  function toggleTheme() {
    const next = !dark;
    document.documentElement.classList.toggle('dark', next);
    try {
      localStorage.setItem('ri-theme', next ? 'dark' : 'light');
    } catch {
      // Session retains toggled theme.
    }
    window.dispatchEvent(new Event('ri-theme-change'));
  }

  function handleSwitchProject(nextId: string) {
    writeBrowserProjectId(nextId || undefined);
    router.refresh();
  }

  const activeProject = projects.find((p) => p.id === activeProjectId);
  const activeMoreItem = allMoreItems.find((m) => m.href === pathname || m.aliases.includes(pathname));

  return (
    <header className="sticky top-0 z-30 border-b border-slate-900/[0.07] bg-white/90 backdrop-blur-md dark:border-slate-100/[0.08] dark:bg-[#0e1525]/90">
      <nav
        aria-label="Primary navigation"
        className="mx-auto flex h-14 max-w-[1440px] items-center gap-3 px-4 sm:px-6"
      >
        <Link
          href="/"
          prefetch={false}
          className="mr-2 inline-flex shrink-0 items-center gap-2.5 rounded-md py-1 text-sm font-semibold tracking-tight text-slate-900 dark:text-slate-100"
        >
          <span
            aria-hidden
            className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-[#0f2354] text-white shadow-sm"
          >
            <svg width="17" height="17" viewBox="0 0 32 32" fill="none">
              <circle cx="9.5" cy="10.5" r="3.2" fill="#93C5FD" />
              <circle cx="22.5" cy="10.5" r="3.2" fill="#E0F2FE" />
              <circle cx="16" cy="22" r="3.4" fill="#34D399" />
              <path
                d="M12.5 11.5L19.5 11.5M11 13.3L14.5 19.2M21 13.3L17.5 19.2"
                stroke="#DBEAFE"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </span>
          <span className="hidden md:inline">Resilient Intelligence</span>
          <span className="md:hidden">RI</span>
        </Link>

        {/* Desktop 5-space journey navigation */}
        <div className="hidden items-center gap-1 lg:flex">
          {primaryLinks.map(({ href, label, aliases }) => {
            const active = pathname === href || aliases.includes(pathname);
            return (
              <Link
                key={href}
                href={href}
                prefetch={false}
                aria-current={active ? 'page' : undefined}
                className={
                  active
                    ? 'rounded-lg bg-[var(--color-accent-soft)] px-3 py-1.5 text-[13.5px] font-semibold text-[var(--color-accent-text)]'
                    : 'rounded-lg px-3 py-1.5 text-[13.5px] font-medium text-slate-600 transition-colors hover:bg-slate-900/[0.04] hover:text-slate-900 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white'
                }
              >
                {label}
              </Link>
            );
          })}

          <div ref={moreRef} className="relative ml-1">
            <button
              type="button"
              aria-expanded={moreOpen}
              aria-haspopup="menu"
              onClick={() => setMoreOpen((v) => !v)}
              className={
                activeMoreItem
                  ? 'inline-flex items-center gap-1 rounded-lg bg-[var(--color-accent-soft)] px-3 py-1.5 text-[13.5px] font-semibold text-[var(--color-accent-text)]'
                  : 'inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-[13.5px] font-medium text-slate-600 transition-colors hover:bg-slate-900/[0.04] hover:text-slate-900 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white'
              }
            >
              <span>{activeMoreItem ? activeMoreItem.label.replace(' Table', '') : 'Workspace'}</span>
              <ChevronDown size={14} aria-hidden className={moreOpen ? 'rotate-180 transition-transform' : 'transition-transform'} />
            </button>
            {moreOpen && (
              <div
                role="menu"
                className="ri-surface-elevated absolute left-0 z-40 mt-2 w-64 space-y-2 p-2"
              >
                {workspaceGroups.map((group) => (
                  <div key={group.heading} className="space-y-0.5">
                    <div className="px-2.5 pt-1 text-[11px] font-semibold tracking-wide text-slate-500 dark:text-slate-400">
                      {group.heading}
                    </div>
                    {group.items.map(({ href, label, aliases }) => {
                      const subActive = pathname === href || aliases.includes(pathname);
                      return (
                        <Link
                          key={href}
                          role="menuitem"
                          href={href}
                          prefetch={false}
                          aria-current={subActive ? 'page' : undefined}
                          onClick={() => setMoreOpen(false)}
                          className={
                            subActive
                              ? 'block rounded-md bg-[var(--color-accent-soft)] px-2.5 py-1.5 text-[13px] font-semibold text-[var(--color-accent-text)]'
                              : 'block rounded-md px-2.5 py-1.5 text-[13px] text-slate-700 hover:bg-slate-900/[0.04] dark:text-slate-200 dark:hover:bg-white/[0.06]'
                          }
                        >
                          {label}
                        </Link>
                      );
                    })}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Always-visible repo switcher (desktop & mobile!) + theme toggle */}
        <div className="ml-auto flex min-w-0 items-center gap-2">
          {projects.length > 0 && (
            <label className="flex min-w-0 items-center gap-1.5 rounded-lg bg-slate-900/[0.045] px-2.5 py-1.5 text-xs transition-colors hover:bg-slate-900/[0.075] dark:bg-white/[0.07] dark:hover:bg-white/[0.11]">
              <FolderGit2 size={14} className="shrink-0 text-slate-500 dark:text-slate-300" aria-hidden />
              <span className="sr-only">Active repository</span>
              <select
                id="ri-active-repo"
                name="active_repository"
                aria-label="Active repository"
                value={activeProject ? activeProject.id : ''}
                onChange={(e) => handleSwitchProject(e.target.value)}
                className="max-w-[140px] sm:max-w-[200px] truncate bg-transparent font-medium text-slate-800 focus:outline-none dark:text-slate-100"
              >
                <option value="" className="bg-white text-slate-900 dark:bg-slate-900 dark:text-slate-100">
                  Choose repository…
                </option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id} className="bg-white text-slate-900 dark:bg-slate-900 dark:text-slate-100">
                    {p.indexed ? p.name : `${p.name} (Unindexed)`}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
            title={dark ? 'Switch to light theme' : 'Switch to dark theme'}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-900/[0.05] dark:text-slate-300 dark:hover:bg-white/[0.08]"
          >
            {dark ? <Sun size={16} /> : <Moon size={16} />}
          </button>
          <button
            type="button"
            aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileOpen}
            onClick={() => setMobileOpen((v) => !v)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-900/[0.05] lg:hidden dark:text-slate-300 dark:hover:bg-white/[0.08]"
          >
            {mobileOpen ? <X size={16} /> : <Menu size={16} />}
          </button>
        </div>
      </nav>

      {/* Mobile grouped navigation drawer */}
      {mobileOpen && (
        <div className="border-t border-slate-200 bg-white px-4 py-4 space-y-4 lg:hidden dark:border-slate-800 dark:bg-[#0e1525]">
          <div className="grid grid-cols-2 gap-1.5">
            {primaryLinks.map(({ href, label, aliases }) => {
              const active = pathname === href || aliases.includes(pathname);
              return (
                <Link
                  key={href}
                  href={href}
                  prefetch={false}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => setMobileOpen(false)}
                  className={
                    active
                      ? 'rounded-lg bg-[var(--color-accent-soft)] px-3 py-2 text-sm font-semibold text-[var(--color-accent-text)]'
                      : 'rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-800'
                  }
                >
                  {label}
                </Link>
              );
            })}
          </div>
          {workspaceGroups.map((group) => (
            <div key={group.heading} className="space-y-1">
              <div className="px-1 text-[11px] font-semibold tracking-wide text-slate-500 dark:text-slate-400">
                {group.heading}
              </div>
              <div className="grid grid-cols-2 gap-1">
                {group.items.map(({ href, label, aliases }) => {
                  const active = pathname === href || aliases.includes(pathname);
                  return (
                    <Link
                      key={href}
                      href={href}
                      prefetch={false}
                      onClick={() => setMobileOpen(false)}
                      className={
                        active
                          ? 'rounded-md bg-[var(--color-accent-soft)] px-2.5 py-1.5 text-xs font-semibold text-[var(--color-accent-text)]'
                          : 'rounded-md px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800'
                      }
                    >
                      {label}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </header>
  );
}

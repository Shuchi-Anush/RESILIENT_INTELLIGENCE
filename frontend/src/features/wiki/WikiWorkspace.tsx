'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { BookOpen, Download, FileText, Search } from 'lucide-react';
import {
  ApiError,
  fetchArchitectureDocument,
  fetchWikiPage,
  postPrepareWiki,
  searchWikiPages,
} from '@/lib/api/client';
import type { MarkdownPageDto, WikiEntryDto, WikiSearchDto } from '@/lib/api/types';
import ErrorBanner from '@/components/ui/ErrorBanner';
import LoadingSpinner from '@/components/ui/LoadingSpinner';
import { formatBytes, formatRiTerm } from '@/lib/utils/identifiers';
import { renderSafeInlineMarkdown } from '@/lib/utils/safeInlineMarkdown';
import { useSourceDrawer } from '@/components/ui/SourceDrawer';

/** Disambiguate duplicate-looking Wiki page titles with their parent folder/module identity. */
function qualifyWikiTitle(entry: WikiEntryDto, allTitles: Map<string, number>): string {
  const cleanTitle = formatRiTerm(entry.title).replace(/^#+\s*/, '').trim();
  const count = allTitles.get(cleanTitle.toLowerCase()) ?? 1;
  if (count <= 1 && !entry.path.includes('--')) return cleanTitle;
  const stem = entry.path.replace(/\.md$/i, '').replace(/\//g, ' · ');
  return `${cleanTitle} (${stem})`;
}

interface Props {
  projectId?: string;
}

function resolveRelativeWikiPath(currentPagePath: string, linkHref: string): string | null {
  const clean = linkHref.split('#')[0]?.split('?')[0]?.trim() ?? '';
  if (!clean || /^https?:\/\//i.test(clean) || clean.startsWith('/') || clean.includes('..')) return null;
  if (!clean.endsWith('.md')) return null;
  const dirParts = currentPagePath.includes('/') ? currentPagePath.split('/').slice(0, -1) : [];
  for (const part of clean.split('/')) {
    if (!part || part === '.') continue;
    dirParts.push(part);
  }
  return dirParts.join('/');
}

function SafeMarkdownDocument({
  markdown,
  currentPath,
  onOpenWikiPage,
  onOpenSource,
}: {
  markdown: string;
  currentPath: string;
  onOpenWikiPage: (path: string) => void;
  onOpenSource: (path: string) => void;
}) {
  const lines = markdown.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let inCode = false;
  let codeBuf: string[] = [];

  function renderInline(text: string): React.ReactNode[] {
    const tokens = text.split(/(\[[^\]]+\]\([^)]+\))/g);
    return tokens.map((tok, i) => {
      const m = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      if (!m) return <span key={i}>{renderSafeInlineMarkdown(tok)}</span>;
      const [, label, href] = m;
      const relMd = href ? resolveRelativeWikiPath(currentPath, href) : null;
      if (relMd) {
        return (
          <button
            key={i}
            type="button"
            onClick={() => onOpenWikiPage(relMd)}
            className="font-medium text-blue-700 hover:underline dark:text-blue-300"
          >
            {label}
          </button>
        );
      }
      if (href && !/^https?:\/\//i.test(href) && !href.startsWith('/') && !href.includes('..') && /\.[a-z0-9]+$/i.test(href)) {
        return (
          <button
            key={i}
            type="button"
            onClick={() => onOpenSource(href)}
            className="font-mono text-[var(--color-accent-text)] hover:underline"
          >
            {label}
          </button>
        );
      }
      return <span key={i} className="font-medium">{label}</span>;
    });
  }

  lines.forEach((raw, idx) => {
    if (raw.startsWith('```')) {
      if (inCode) {
        blocks.push(
          <pre key={`code-${idx}`} className="my-2 overflow-x-auto rounded border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200">
            {codeBuf.join('\n')}
          </pre>,
        );
        codeBuf = [];
        inCode = false;
      } else {
        inCode = true;
      }
      return;
    }
    if (inCode) {
      codeBuf.push(raw);
      return;
    }
    const line = raw.trimEnd();
    if (line.startsWith('*') && line.endsWith('*') && !line.startsWith('**') && line.includes('](')) {
      blocks.push(<p key={idx}><em>{renderInline(line.slice(1, -1))}</em></p>);
      return;
    }
    if (!line.trim()) {
      blocks.push(<div key={idx} className="h-2" />);
    } else if (/^-{3,}$/.test(line.trim())) {
      blocks.push(<hr key={idx} className="my-2 border-slate-200 dark:border-slate-800" />);
    } else if (line.startsWith('> ')) {
      blocks.push(
        <blockquote key={idx} className="border-l-2 border-slate-300 pl-3 text-sm italic text-slate-600 dark:border-slate-700 dark:text-slate-300">
          {renderInline(line.slice(2))}
        </blockquote>,
      );
    } else if (line.startsWith('# ')) {
      blocks.push(<h2 key={idx} className="mt-3 text-lg font-semibold text-slate-900 dark:text-slate-100">{renderInline(line.slice(2))}</h2>);
    } else if (line.startsWith('## ')) {
      blocks.push(<h3 key={idx} className="mt-3 text-base font-semibold text-slate-800 dark:text-slate-100">{renderInline(line.slice(3))}</h3>);
    } else if (line.startsWith('### ')) {
      blocks.push(<h4 key={idx} className="mt-2 text-sm font-semibold text-slate-800 dark:text-slate-200">{renderInline(line.slice(4))}</h4>);
    } else if (/^\s*[-*]\s+/.test(line)) {
      blocks.push(
        <div key={idx} className="ml-4 flex gap-2 text-sm text-slate-700 dark:text-slate-300">
          <span className="text-slate-400">•</span>
          <span>{renderInline(line.replace(/^\s*[-*]\s+/, ''))}</span>
        </div>,
      );
    } else {
      blocks.push(<p key={idx} className="text-sm leading-relaxed text-slate-700 dark:text-slate-300">{renderInline(line)}</p>);
    }
  });

  if (inCode && codeBuf.length > 0) {
    blocks.push(
      <pre key="code-tail" className="my-2 overflow-x-auto rounded border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-200">
        {codeBuf.join('\n')}
      </pre>,
    );
  }

  return <div className="space-y-1">{blocks}</div>;
}

export default function WikiWorkspace({ projectId }: Props) {
  const { openSource } = useSourceDrawer();
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [searchResult, setSearchResult] = useState<WikiSearchDto | null>(null);
  const [mode, setMode] = useState<'wiki' | 'architecture'>('wiki');
  const [selectedPath, setSelectedPath] = useState<string>('index.md');
  const [pageDoc, setPageDoc] = useState<MarkdownPageDto | null>(null);
  const [loadingList, setLoadingList] = useState(Boolean(projectId));
  const [loadingPage, setLoadingPage] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [error, setError] = useState<Error | ApiError | null>(null);

  const pageRequest = useRef(0);
  const directoryRequest = useRef(0);
  const prepared = useRef<Promise<unknown> | null>(null);

  const loadPage = useCallback(
    async (kind: 'wiki' | 'architecture', path: string, line = 1) => {
      if (!projectId) return;
      const request = ++pageRequest.current;
      setLoadingPage(true);
      try {
        const doc =
          kind === 'architecture'
            ? await fetchArchitectureDocument(projectId, line, 120)
            : await fetchWikiPage(projectId, path, line, 120);
        if (request !== pageRequest.current) return;
        setPageDoc(doc);
        setMode(kind);
        if (kind === 'wiki') setSelectedPath(path);
        setError(null);
      } catch (e) {
        if (request === pageRequest.current) setError(e instanceof Error ? e : new Error(String(e)));
      } finally {
        if (request === pageRequest.current) setLoadingPage(false);
      }
    },
    [projectId],
  );

  const loadDirectory = useCallback(
    async (qText: string, off: number, autoPrepareIfMissing = false) => {
      if (!projectId) return;
      const request = ++directoryRequest.current;
      setLoadingList(true);
      try {
        if (autoPrepareIfMissing || !prepared.current) {
          setPreparing(true);
          prepared.current = postPrepareWiki(projectId);
        }
        await prepared.current;
        if (request !== directoryRequest.current) return;
        const res = await searchWikiPages(projectId, qText, off, 20);
        if (request !== directoryRequest.current) return;
        setSearchResult(res);
        setError(null);
        const first = res.pages.find(p => p.path === 'index.md') ?? res.pages[0];
        if (first && !pageDoc && !pageRequest.current) void loadPage('wiki', first.path);
      } catch (e) {
        if (request !== directoryRequest.current) return;
        prepared.current = null;
        setError(e instanceof Error ? e : new Error(String(e)));
      } finally {
        if (request === directoryRequest.current) {
          setPreparing(false);
          setLoadingList(false);
        }
      }
    },
    [projectId, pageDoc, loadPage],
  );

  useEffect(() => {
    if (!projectId) return;
    const generation = directoryRequest;
    const t = window.setTimeout(() => {
      void loadDirectory(query, offset, offset === 0 && !query);
    }, query ? 150 : 0);
    return () => { window.clearTimeout(t); generation.current++; };
  }, [projectId, query, offset]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!projectId) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
        Select an indexed repository in the top bar or open one on{' '}
        <Link href="/" className="font-medium text-blue-700 hover:underline dark:text-blue-300">Overview</Link>{' '}
        to browse generated documentation.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => { void loadPage('wiki', selectedPath || 'index.md', 1); }}
            className={mode === 'wiki' ? 'font-semibold text-blue-700 dark:text-blue-300' : 'text-slate-600 hover:text-slate-900 dark:text-slate-300'}
          >
            Module Pages ({searchResult?.total ?? 0})
          </button>
          <span className="text-slate-300 dark:text-slate-700">|</span>
          <button
            type="button"
            onClick={() => { void loadPage('architecture', 'GRAPH_REPORT.md', 1); }}
            className={mode === 'architecture' ? 'font-semibold text-blue-700 dark:text-blue-300' : 'text-slate-600 hover:text-slate-900 dark:text-slate-300'}
          >
            Architecture Report
          </button>
          {searchResult?.snapshot && (
            <span className="text-[11px] tabular-nums text-slate-600 dark:text-slate-300">
              Snapshot #{searchResult.snapshot.snapshot_sequence}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/explore"
            prefetch={false}
            className="rounded border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            Code Graph →
          </Link>
          <Link
            href="/exports"
            prefetch={false}
            className="inline-flex items-center gap-1 rounded border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <Download size={12} aria-hidden /> Exports &amp; Callflow ZIP
          </Link>
        </div>
      </div>

      {error && <ErrorBanner error={error} onRetry={() => { void loadDirectory(query, offset, true); }} />}

      <div className="grid min-w-0 gap-4 lg:grid-cols-[290px_minmax(0,1fr)]">
        <aside className="rounded-lg border border-slate-200 bg-white p-3 space-y-3 dark:border-slate-800 dark:bg-slate-900">
          <label className="flex items-center gap-2 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs focus-within:ring-2 focus-within:ring-blue-600 dark:border-slate-700">
            <Search size={14} className="text-slate-500 dark:text-slate-400" aria-hidden />
            <span className="sr-only">Search Wiki pages</span>
            <input
              id="wiki-search"
              name="wiki_search"
              type="text"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setOffset(0);
              }}
              placeholder="Search Wiki titles or text…"
              className="w-full bg-transparent text-slate-900 dark:text-slate-100"
            />
          </label>

          {preparing ? (
            <div className="flex items-center gap-2 py-4 text-xs text-slate-500">
              <LoadingSpinner /> Building native Wiki bundle…
            </div>
          ) : loadingList ? (
            <div className="py-4"><LoadingSpinner /></div>
          ) : (
            <>
              <ul className="max-h-[520px] space-y-1 overflow-y-auto text-xs">
                {(() => {
                  const titleCounts = new Map<string, number>();
                  for (const e of searchResult?.pages ?? []) {
                    const key = formatRiTerm(e.title).replace(/^#+\s*/, '').trim().toLowerCase();
                    titleCounts.set(key, (titleCounts.get(key) ?? 0) + 1);
                  }
                  return (searchResult?.pages ?? []).map((entry: WikiEntryDto) => {
                    const active = mode === 'wiki' && selectedPath === entry.path;
                    const displayTitle = qualifyWikiTitle(entry, titleCounts);
                    return (
                      <li key={entry.path}>
                        <button
                          type="button"
                          onClick={() => { void loadPage('wiki', entry.path, 1); }}
                          className={
                            active
                              ? 'w-full rounded-md bg-blue-50 p-2 text-left text-blue-900 dark:bg-blue-950 dark:text-blue-100'
                              : 'w-full rounded-md p-2 text-left hover:bg-slate-100 dark:hover:bg-slate-800'
                          }
                        >
                          <div className="flex items-center justify-between gap-2 font-medium">
                            <span className="inline-flex items-center gap-1.5 truncate">
                              <FileText size={13} className="shrink-0" aria-hidden />
                              <span className="truncate" title={displayTitle}>{displayTitle}</span>
                            </span>
                            <span className="shrink-0 font-mono text-[10px] text-slate-500 dark:text-slate-400">{formatBytes(entry.bytes)}</span>
                          </div>
                          <div className="mt-0.5 truncate font-mono text-[10px] text-slate-500 dark:text-slate-400">{entry.path}</div>
                        </button>
                      </li>
                    );
                  });
                })()}
                {searchResult?.pages.length === 0 && (
                  <li className="p-2 text-slate-500">No Wiki pages matched &ldquo;{query}&rdquo;.</li>
                )}
              </ul>
              {searchResult && searchResult.total > searchResult.limit && (
                <div className="flex justify-between pt-2 text-xs font-medium text-blue-700 dark:text-blue-300">
                  <button type="button" disabled={offset <= 0} className="disabled:opacity-40" onClick={() => setOffset(Math.max(0, offset - searchResult.limit))}>
                    Previous
                  </button>
                  <button type="button" disabled={offset + searchResult.limit >= searchResult.total} className="disabled:opacity-40" onClick={() => setOffset(offset + searchResult.limit)}>
                    Next
                  </button>
                </div>
              )}
            </>
          )}
        </aside>

        <section className="min-w-0 rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
          {loadingPage ? (
            <div className="py-8"><LoadingSpinner /></div>
          ) : pageDoc ? (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3 dark:border-slate-800">
                <div>
                  <h2 className="inline-flex items-center gap-2 text-lg font-semibold text-slate-900 dark:text-slate-100">
                    <BookOpen size={18} className="text-blue-600 dark:text-blue-400" aria-hidden />
                    {mode === 'architecture' ? 'Architecture Report' : formatRiTerm(pageDoc.title)}
                  </h2>
                  <details className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                    <summary className="cursor-pointer select-none hover:underline">
                      Lines {pageDoc.start_line}–{pageDoc.end_line} of {pageDoc.total_lines} · Technical metadata
                    </summary>
                    <span className="font-mono">{pageDoc.path} · sha256 {pageDoc.content_sha256.slice(0, 14)}</span>
                  </details>
                </div>
                {pageDoc.next_line && (
                  <button
                    type="button"
                    onClick={() => { void loadPage(mode, pageDoc.path, pageDoc.next_line ?? 1); }}
                    className="rounded border border-blue-200 bg-blue-50 px-3 py-1 text-xs font-medium text-blue-700 hover:bg-blue-100 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-300"
                  >
                    Next lines (from L{pageDoc.next_line}) →
                  </button>
                )}
              </div>

              {pageDoc.truncated_lines && (
                <div className="rounded bg-amber-50 px-3 py-1.5 text-xs text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                  Long lines clipped to 512 characters for safe preview. Download full bundle from Exports if needed.
                </div>
              )}

              <SafeMarkdownDocument
                markdown={(() => {
                  const formatted = formatRiTerm(pageDoc.markdown);
                  const expectedHeading = (mode === 'architecture' ? 'Architecture Report' : formatRiTerm(pageDoc.title)).trim().toLowerCase();
                  const lines = formatted.split(/\r?\n/);
                  const firstIdx = lines.findIndex((l) => l.trim().length > 0);
                  if (firstIdx >= 0 && lines[firstIdx]!.startsWith('# ')) {
                    const mdTitle = lines[firstIdx]!.slice(2).trim().toLowerCase();
                    if (mdTitle === expectedHeading) {
                      return lines.slice(firstIdx + 1).join('\n');
                    }
                  }
                  return formatted;
                })()}
                currentPath={pageDoc.path}
                onOpenWikiPage={(target) => { void loadPage('wiki', target, 1); }}
                onOpenSource={(target) => openSource(target, 1, projectId)}
              />
              <p className="border-t border-slate-900/[0.06] pt-3 text-[11px] text-slate-500 dark:border-slate-100/[0.07] dark:text-slate-400">
                Built with pinned upstream extraction libraries ·{' '}
                <Link href="/settings#licenses" prefetch={false} className="hover:underline">Attribution &amp; notices</Link>
              </p>
            </>
          ) : (
            <div className="py-12 text-center text-sm text-slate-600 dark:text-slate-300">
              Select a Wiki page on the left or switch to Architecture Report.
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

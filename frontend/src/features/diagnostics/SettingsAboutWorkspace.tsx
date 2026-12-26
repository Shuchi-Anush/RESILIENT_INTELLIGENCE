'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { CheckCircle2, RefreshCw } from 'lucide-react';
import { fetchAnswerCapabilities } from '@/lib/api/client';
import { readBrowserProjectId } from '@/lib/api/projectScope';
import type { AnswerCapabilitiesDto } from '@/lib/api/types';
import StatusBadge from '@/components/ui/StatusBadge';

export const PREFERRED_MODEL_KEY = 'ri-preferred-ollama-model';

type SettingsTab = 'ai' | 'about';

export default function SettingsAboutWorkspace({ initialProjectId }: { initialProjectId?: string }) {
  const [tab, setTab] = useState<SettingsTab>('ai');
  const [answerCaps, setAnswerCaps] = useState<AnswerCapabilitiesDto | null>(null);
  const [testing, setTesting] = useState(false);
  const [probeLatencyMs, setProbeLatencyMs] = useState<number | null>(null);
  const [probeError, setProbeError] = useState<string | null>(null);
  const [preferredModel, setPreferredModel] = useState<string>(() => {
    if (typeof window === 'undefined') return '';
    try { return window.localStorage.getItem(PREFERRED_MODEL_KEY) ?? ''; } catch { return ''; }
  });
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const projectId = initialProjectId ?? readBrowserProjectId();

  const selectTab = (next: SettingsTab) => {
    setTab(next);
    if (typeof window !== 'undefined') {
      const nextUrl = next === 'about' ? `${window.location.pathname}#licenses` : window.location.pathname;
      window.history.replaceState(null, '', nextUrl);
    }
  };

  useEffect(() => {
    const syncHash = () => {
      setTab(window.location.hash === '#licenses' ? 'about' : 'ai');
    };
    const raf = window.requestAnimationFrame(syncHash);
    window.addEventListener('hashchange', syncHash);
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener('hashchange', syncHash);
    };
  }, []);

  async function probeCapabilities(pid: string) {
    setTesting(true);
    setProbeError(null);
    const t0 = Date.now();
    try {
      const caps = await fetchAnswerCapabilities(pid);
      setAnswerCaps(caps);
      setProbeLatencyMs(Math.max(1, Date.now() - t0));
    } catch (e) {
      setAnswerCaps(null);
      setProbeError(e instanceof Error ? e.message : 'Unable to reach local AI capability probe.');
    } finally {
      setTesting(false);
    }
  }

  useEffect(() => {
    if (!projectId) return;
    let active = true;
    const ctrl = new AbortController();
    fetchAnswerCapabilities(projectId, ctrl.signal)
      .then((c) => { if (active) setAnswerCaps(c); })
      .catch(() => { if (active) setAnswerCaps(null); });
    return () => {
      active = false;
      ctrl.abort();
    };
  }, [projectId]);

  function handleSaveModelPref() {
    try {
      if (preferredModel) window.localStorage.setItem(PREFERRED_MODEL_KEY, preferredModel);
      else window.localStorage.removeItem(PREFERRED_MODEL_KEY);
      setSavedNotice(
        preferredModel
          ? `Preferred browser model set to "${preferredModel}". Ask RI will preselect it when Local AI is online.`
          : 'Cleared browser model preference (uses server default when available).',
      );
    } catch {
      setSavedNotice('Could not save preference to browser storage.');
    }
  }

  const selectableModels = (answerCaps?.installed_models ?? []).filter((m) => m.selectable);

  return (
    <div className="space-y-5">
      {/* Tab Switcher: keeps primary Settings clean and separates Third-Party Notices */}
      <div className="flex flex-wrap gap-1 border-b border-slate-200 dark:border-slate-800" role="tablist" aria-label="Settings sections">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'ai'}
          onClick={() => selectTab('ai')}
          className={
            tab === 'ai'
              ? 'border-b-2 border-blue-600 px-4 py-2 text-sm font-semibold text-blue-700 dark:border-blue-400 dark:text-blue-300'
              : 'px-4 py-2 text-sm font-medium text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100'
          }
        >
          Local AI &amp; Preferences
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'about'}
          onClick={() => selectTab('about')}
          className={
            tab === 'about'
              ? 'border-b-2 border-blue-600 px-4 py-2 text-sm font-semibold text-blue-700 dark:border-blue-400 dark:text-blue-300'
              : 'px-4 py-2 text-sm font-medium text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100'
          }
        >
          About RI &amp; Notices
        </button>
      </div>

      {tab === 'ai' && (
        <div className="space-y-5">
          {/* Local Ollama Configuration, Model Discovery & Connection Test */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                  Local AI Inference (Optional Ollama)
                </h2>
                <p className="text-xs text-slate-600 dark:text-slate-300">
                  Deterministic graph answers always work offline. Enable local Ollama on loopback solely to summarize already-verified citations.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={answerCaps?.ollama_available ? 'ONLINE' : 'NOT RUNNING'} />
                <button
                  type="button"
                  disabled={!projectId || testing}
                  onClick={() => { if (projectId) void probeCapabilities(projectId); }}
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  <RefreshCw size={13} aria-hidden className={testing ? 'animate-spin' : ''} />
                  {testing ? 'Testing…' : 'Test connection & discover models'}
                </button>
              </div>
            </div>

            {probeError && (
              <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">
                Connection test failed: {probeError}
              </div>
            )}

            {!projectId ? (
              <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300">
                Select a repository in the top bar to test live local AI availability and discover installed models.
              </p>
            ) : answerCaps ? (
              <div className="space-y-4">
                <div className="grid gap-3 text-xs sm:grid-cols-3">
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950">
                    <div className="text-slate-500 dark:text-slate-400">Server-configured model</div>
                    <div className="mt-1 font-mono font-semibold text-slate-900 dark:text-slate-100">
                      {answerCaps.model ?? 'Not configured (deterministic mode)'}
                    </div>
                  </div>
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950">
                    <div className="text-slate-500 dark:text-slate-400">Available modes</div>
                    <div className="mt-1 font-mono text-slate-900 dark:text-slate-100">
                      {answerCaps.providers.join(', ')}
                    </div>
                  </div>
                  <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950">
                    <div className="text-slate-500 dark:text-slate-400">Connection status</div>
                    <div className="mt-1 text-slate-800 dark:text-slate-200">
                      {answerCaps.ollama_available
                        ? `Loopback inference ready${probeLatencyMs ? ` (${probeLatencyMs} ms)` : ''}`
                        : (answerCaps.reason ?? 'Ollama not detected — deterministic retrieval active')}
                    </div>
                  </div>
                </div>

                {/* Preferred Browser Model Control */}
                <div className="flex flex-wrap items-end gap-3 rounded-md border border-slate-200 bg-slate-50/70 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-950/60">
                  <label className="flex-1 min-w-56 space-y-1">
                    <span className="font-medium text-slate-800 dark:text-slate-200">Preferred model in Ask RI (browser preference)</span>
                    {selectableModels.length > 0 ? (
                      <select
                        value={preferredModel}
                        onChange={(e) => setPreferredModel(e.target.value)}
                        className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
                      >
                        <option value="">Use server default ({answerCaps.model ?? 'auto'})</option>
                        {selectableModels.map((m) => (
                          <option key={m.name} value={m.name}>
                            {m.name} ({m.size_gib} GiB · {m.parameter_size || 'GGUF'})
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        value={preferredModel}
                        onChange={(e) => setPreferredModel(e.target.value)}
                        placeholder="e.g. gemma3:4b or phi3:mini"
                        className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
                      />
                    )}
                  </label>
                  <button
                    type="button"
                    onClick={handleSaveModelPref}
                    className="rounded-md bg-blue-700 px-3.5 py-1.5 font-semibold text-white hover:bg-blue-800 dark:bg-blue-600 dark:hover:bg-blue-500"
                  >
                    Save preference
                  </button>
                  <Link
                    href="/ask"
                    prefetch={false}
                    className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                  >
                    Open Ask RI →
                  </Link>
                </div>

                {savedNotice && (
                  <p role="status" className="inline-flex items-center gap-1.5 text-xs text-emerald-700 dark:text-emerald-300">
                    <CheckCircle2 size={14} aria-hidden /> {savedNotice}
                  </p>
                )}

                {answerCaps.installed_models && answerCaps.installed_models.length > 0 && (
                  <div className="overflow-x-auto rounded-md border border-slate-200 dark:border-slate-800">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-[11px] uppercase tracking-wide text-slate-600 dark:bg-slate-950 dark:text-slate-300">
                        <tr>
                          <th className="px-3 py-2">Discovered Model</th>
                          <th className="px-3 py-2">Role</th>
                          <th className="px-3 py-2">Size</th>
                          <th className="px-3 py-2">Parameters / Quant</th>
                          <th className="px-3 py-2">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                        {answerCaps.installed_models.map((m) => (
                          <tr key={m.name} className="bg-white dark:bg-slate-900">
                            <td className="px-3 py-2 font-mono font-medium text-slate-900 dark:text-slate-100">{m.name}</td>
                            <td className="px-3 py-2 font-mono text-slate-600 dark:text-slate-300">{m.role}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-600 dark:text-slate-300">{m.size_gib} GiB</td>
                            <td className="px-3 py-2 font-mono text-slate-600 dark:text-slate-300">
                              {[m.parameter_size, m.quantization_level].filter(Boolean).join(' · ') || 'GGUF'}
                            </td>
                            <td className="px-3 py-2">
                              <span className={m.selectable ? 'text-emerald-700 dark:text-emerald-300' : 'text-amber-700 dark:text-amber-300'}>
                                {m.note}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            ) : (
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Click &ldquo;Test connection &amp; discover models&rdquo; to probe loopback Ollama.
              </p>
            )}

            <details className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950">
              <summary className="cursor-pointer select-none font-medium text-slate-800 dark:text-slate-100">
                Safety boundaries &amp; launcher setup instructions
              </summary>
              <div className="mt-2 space-y-2 text-slate-600 dark:text-slate-300">
                <p>
                  Local AI connects strictly to loopback <span className="font-mono">127.0.0.1</span> with <span className="font-mono">OLLAMA_NO_CLOUD=1</span>, caps CPU models at 6 GiB (<span className="font-mono">num_gpu: 0</span>, immediate unload via <span className="font-mono">keep_alive: 0</span>), and never edits beliefs or fabricates citations. Saving a browser preference does not start external daemons.
                </p>
                <p>
                  Recommended local CPU models: <span className="font-mono">phi3:mini</span> (2.0 GiB), <span className="font-mono">gemma3:4b</span> (3.1 GiB). Embedding-only models such as <span className="font-mono">nomic-embed-text:latest</span> are excluded from chat answers.
                </p>
                <pre className="overflow-x-auto rounded border border-slate-200 bg-white p-2 font-mono text-[11px] text-slate-800 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200">
{`$env:OLLAMA_NO_CLOUD = "1"; ollama serve
.\\scripts\\start-ri.ps1 -Profile extended -Mode prod -RuntimeName ri_workspace -OllamaModel gemma3:4b -ImportRoot "D:\\path\\to\\repos"`}
                </pre>
              </div>
            </details>
          </section>

          {/* Single link to shared Diagnostics — eliminates duplicate storage card */}
          <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-5 py-4 dark:border-slate-800 dark:bg-slate-900">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                System Health, Storage &amp; Recovery
              </h2>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Diagnostics live in one shared workspace view to avoid duplicate status panels.
              </p>
            </div>
            <Link
              href="/diagnostics"
              prefetch={false}
              className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
            >
              Open Diagnostics →
            </Link>
          </section>
        </div>
      )}

      {tab === 'about' && (
        <div className="space-y-5">
          <section className="rounded-lg border border-slate-200 bg-white p-5 space-y-3 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Resilient Intelligence</h2>
                <p className="text-xs text-slate-600 dark:text-slate-300">
                  Temporal Evidence Graph &amp; Dependency-Aware Belief Maintenance
                </p>
              </div>
              <span className="rounded bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-800 dark:bg-blue-950 dark:text-blue-200">
                Local-first · Human-operated
              </span>
            </div>
            <p className="text-sm text-slate-700 dark:text-slate-300">
              Resilient Intelligence is a human-centered codebase intelligence system. Structural extraction, clustering, documentation bundles, and graph export templates reuse pinned upstream open-source libraries, kept strictly separate from RI&apos;s bitemporal ledger, source-scoped evidence contract, explicit belief dependencies, and targeted revalidation engine.
            </p>
            <div className="flex flex-wrap gap-2 pt-1 text-xs font-medium">
              <Link href="/research" prefetch={false} className="rounded border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200">
                Research Lab →
              </Link>
              <Link href="/evidence" prefetch={false} className="rounded border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200">
                Evidence →
              </Link>
              <Link href="/exports" prefetch={false} className="rounded border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200">
                Exports →
              </Link>
            </div>
          </section>

          <section id="licenses" className="rounded-lg border border-slate-200 bg-white p-5 space-y-4 dark:border-slate-800 dark:bg-slate-900">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Third-Party Software Notices &amp; Attribution
              </h2>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Required upstream attribution retained under Apache License 2.0 and MIT License terms.
              </p>
            </div>

            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-950">
              <div className="font-semibold text-slate-900 dark:text-slate-100">
                Graphify v0.9.133 — Copyright 2026 Safi Shamsi and the Graphify contributors
              </div>
              <pre className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-slate-700 dark:text-slate-300">
{`Apache License, Version 2.0 (NOTICE):
This product bundles unmodified Graphify 0.9.133 components licensed under the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0).
Portions of Graphify were contributed under the MIT License prior to relicensing and remain available under those terms:

MIT License
Copyright (c) 2026 Safi Shamsi

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.`}
              </pre>
            </div>

            <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-950">
              <div className="font-semibold text-slate-900 dark:text-slate-100">
                vis-network@9.1.6 — Bundled Offline Graph Renderer
              </div>
              <p className="text-slate-700 dark:text-slate-300">
                Inlined locally inside self-contained offline interactive HTML exports with SHA-384 integrity verification and zero external CDN requests during runtime. Dual-licensed under Apache License 2.0 OR MIT License (Copyright Vis.js contributors).
              </p>
            </div>

            <p className="text-xs text-slate-600 dark:text-slate-400">
              Additional core components include Python, FastAPI, Starlette, Pydantic, NetworkX, Uvicorn, Tree-sitter, Next.js, React, Tailwind CSS, and Lucide Icons under their respective OSI-approved licenses in project manifests.
            </p>
          </section>
        </div>
      )}
    </div>
  );
}

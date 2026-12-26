'use client';

import { useEffect } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import { fetchProjectChanges } from './client';
import { readBrowserProjectId } from './projectScope';
import type { CodeGraphSummaryDto } from './types';

// The API also checks the original checkout on every structural read and download.
export function useOriginFreshness(
  available: boolean,
  setSummary: Dispatch<SetStateAction<CodeGraphSummaryDto | null>>,
) {
  useEffect(() => {
    const id = readBrowserProjectId();
    if (!available || !id) return;
    const controller = new AbortController();
    let pending = false;
    async function check() {
      if (pending || document.hidden || !id) return;
      pending = true;
      let message = 'Cannot verify source freshness. Check the repository and refresh Changes.';
      try {
        const changes = await fetchProjectChanges(id, controller.signal);
        if (readBrowserProjectId() === id && !Object.values(changes).some(paths => paths.length)) return;
        message = 'Source changed. Review and refresh Changes before using the Code Graph or exports.';
      } catch {
        // Missing or unreadable files must never appear current.
      } finally {
        pending = false;
      }
      if (!controller.signal.aborted) {
        setSummary(previous => previous && { ...previous, status: 'stale', message });
      }
    }
    const timer = window.setInterval(check, 15000);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [available, setSummary]);
}


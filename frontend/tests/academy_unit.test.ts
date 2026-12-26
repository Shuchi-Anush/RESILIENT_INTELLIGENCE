import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ACADEMY_MODULES,
  ACADEMY_STORAGE_KEY,
  countAcademyProgress,
  markModuleComplete,
  readAcademyState,
  replayFirstRun,
  resetAcademyOnly,
  skipFirstRun,
} from '../src/lib/onboarding/academyState';

function createMemoryWindow() {
  const store = new Map<string, string>();
  const mockStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v); },
    removeItem: (k: string) => { store.delete(k); },
    clear: () => { store.clear(); },
  };
  const listeners = new Map<string, Set<EventListener>>();
  const mockWindow = {
    localStorage: mockStorage,
    addEventListener: (t: string, fn: EventListener) => {
      if (!listeners.has(t)) listeners.set(t, new Set());
      listeners.get(t)!.add(fn);
    },
    removeEventListener: (t: string, fn: EventListener) => {
      listeners.get(t)?.delete(fn);
    },
  };
  return { store, mockWindow };
}

test('RI Academy covers all 9 core workflow areas without duplicates', () => {
  assert.equal(ACADEMY_MODULES.length, 9);
  const ids = new Set(ACADEMY_MODULES.map((m) => m.id));
  assert.equal(ids.size, 9);
  for (const mod of ACADEMY_MODULES) {
    assert.ok(mod.illustrativeExample.toLowerCase().includes('illustrative example'));
    assert.ok(mod.href.startsWith('/'));
  }
});

test('skip, replay, action-over-guide precedence, and reset isolation', () => {
  const prevWindow = (globalThis as { window?: unknown }).window;
  const { store, mockWindow } = createMemoryWindow();
  (globalThis as { window?: unknown }).window = mockWindow;
  try {
    // Seed unrelated browser state that MUST survive tutorial reset.
    store.set('ri-selected-project', 'demo-project-123456');
    store.set('ri-theme', 'dark');

    resetAcademyOnly();
    assert.equal(countAcademyProgress(readAcademyState()).done, 0);
    assert.equal(readAcademyState().firstRunDismissed, false);

    skipFirstRun();
    assert.equal(readAcademyState().firstRunDismissed, true);

    replayFirstRun();
    assert.equal(readAcademyState().firstRunDismissed, false);

    markModuleComplete('ask-grounded', 'guide');
    assert.equal(readAcademyState().completed['ask-grounded']?.via, 'guide');

    // Action verification upgrades guide review, and guide never downgrades action.
    markModuleComplete('ask-grounded', 'action');
    assert.equal(readAcademyState().completed['ask-grounded']?.via, 'action');
    markModuleComplete('ask-grounded', 'guide');
    assert.equal(readAcademyState().completed['ask-grounded']?.via, 'action');

    const prog = countAcademyProgress(readAcademyState());
    assert.equal(prog.done, 1);
    assert.equal(prog.verifiedByAction, 1);
    assert.ok(store.has(ACADEMY_STORAGE_KEY));

    resetAcademyOnly();
    assert.equal(store.has(ACADEMY_STORAGE_KEY), false);
    assert.equal(countAcademyProgress(readAcademyState()).done, 0);
    // Unrelated workspace preferences MUST remain intact.
    assert.equal(store.get('ri-selected-project'), 'demo-project-123456');
    assert.equal(store.get('ri-theme'), 'dark');
  } finally {
    if (prevWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = prevWindow;
    }
  }
});

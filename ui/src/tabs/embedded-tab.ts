import { Layout, Tab } from '@sdk';
import type { DockPointer } from '@src/navigation/DockPointer';
import { useSyncExternalStore } from 'react';

/**
 * A framed `/win/` view (forkit's per-issue terminal) saves no tab: `/win/` and `/dock/` share one Tab
 * identity, so a saved row put the frame's terminal in the main window too. It runs a tab of its own page.
 */
export function isEmbeddedView(dock: DockPointer): boolean {
  return dock.layout === Layout.WIN && isFramed();
}

/** This page runs inside a frame (a forkit view, or a web page tab showing a Flowpad address). */
export function isFramed(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.self !== window.top;
  } catch {
    return true; // a cross-origin parent: framed all the same
  }
}

let embeddedTab: Tab | null = null;
const listeners = new Set<() => void>();

/** The loader's one write for a framed view: this page's own tab, never saved (built here, not in render). */
export function setEmbeddedTab(dock: DockPointer): void {
  const key = dock.tabHash;
  if (!key || embeddedTab?.getKey() === key) return;
  embeddedTab = new Tab({
    id: crypto.randomUUID(), // a well-formed id for a row that is never saved
    pointer: dock.toJSON() ?? undefined,
    target_type: dock.targetTypeId?.type ?? null,
    target_id: dock.targetTypeId?.id ?? null,
  });
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function resetEmbeddedTabForTests(): void {
  embeddedTab = null;
}

/** This page's local tab when it is a framed view, else null. */
export function useEmbeddedTab(): Tab | null {
  return useSyncExternalStore(subscribe, () => embeddedTab);
}

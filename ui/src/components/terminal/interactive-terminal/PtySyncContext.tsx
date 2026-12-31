import { createContext, useCallback, useContext, useSyncExternalStore } from 'react';
import type { Terminal } from '@xterm/xterm';
import type { PtySyncSession, PtySyncSnapshot } from '@sdk/pty-sync/PtySyncSession.js';
import { useScrollSync, type VisibleRows } from '@sdk/pty-sync/ui/useScrollSync.js';
import { FrozenWhenHidden } from './FrozenWhenHidden';

// Context holds the stable session object, NOT the snapshot
const PtySyncContext = createContext<PtySyncSession | null>(null);

// ── Provider ────────────────────────────────────────────────────────────────

interface PtySyncProviderProps {
  session: PtySyncSession;
  children: React.ReactNode;
}

export function PtySyncProvider({ session, children }: PtySyncProviderProps) {
  return <PtySyncContext.Provider value={session}>{children}</PtySyncContext.Provider>;
}

// ── Hooks ────────────────────────────────────────────────────────────────────

/**
 * Access the PtySyncSession snapshot reactively.
 * Re-renders when version increments (chunk processed, resize, session switch).
 *
 * Must be called inside a <PtySyncProvider>.
 */
export function usePtySync(live = true): PtySyncSnapshot {
  const session = useContext(PtySyncContext);
  if (!session) throw new Error('usePtySync must be used within PtySyncProvider');
  return usePtySyncSession(session, (snapshot) => snapshot, live);
}

/**
 * One field of a PtySyncSession's snapshot, without requiring a PtySyncProvider. Re-renders only when THAT
 * field changes: the snapshot is new on every output frame, so name what is drawn.
 *
 * Not `live` (hidden): does not listen. The value is still read on every render, so the first render after
 * it is shown again has the current one.
 */
export function usePtySyncSession<T>(session: PtySyncSession, pick: (snapshot: PtySyncSnapshot) => T, live = true): T {
  const subscribe = useCallback((cb: () => void) => (live ? session.subscribe(cb) : () => {}), [session, live]);
  const getSnapshot = () => pick(session.getSnapshot());
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}

// ── Gutters ──────────────────────────────────────────────────────────────────

interface GutterSlotProps {
  active: boolean;
  term: Terminal | null;
  /** Row height until the terminal can be asked. */
  cellHeight: number;
  children: (view: VisibleRows, snapshot: PtySyncSnapshot) => React.ReactNode;
}

/**
 * Draws one gutter beside the terminal, again on output and on scroll. It listens for itself so that neither
 * re-renders the whole terminal view; while hidden it does not listen, and draws the current state when shown.
 * Every gutter listens to the whole snapshot: a resize that does not scroll is only told there.
 */
export function GutterSlot({ active, term, cellHeight, children }: GutterSlotProps) {
  const snapshot = usePtySync(active);
  const view = useScrollSync(term, snapshot.adapter, active) ?? { viewportY: 0, rows: term?.rows ?? 24, cellHeight };
  return <FrozenWhenHidden active={active}>{active && children(view, snapshot)}</FrozenWhenHidden>;
}

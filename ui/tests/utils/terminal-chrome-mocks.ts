/**
 * Module stand-ins shared by the terminal unit tests that mount `InteractiveTerminal`
 * with its chrome inert. Each export is one `vi.mock` factory's module:
 *
 *   vi.mock('@src/navigation', async () => (await import('../utils/terminal-chrome-mocks')).navigation);
 */
import type { ReactNode } from 'react';

/** Inert pty-sync session: the terminal's lifecycle effect can call initialize / dispose with no live adapter. */
const PTY_SNAPSHOT = { adapter: null, vt: null, refLines: [], version: 0 };
const EMPTY_WINDOWS: string[] = [];

export const ptySyncSession = {
  PtySyncSession: class {
    initialize() {}
    getSnapshot() {
      return PTY_SNAPSHOT;
    }
    initSegments() {}
    notifyBufferReady() {}
    processChunk() {}
    resetSession() {}
    dispose() {}
    subscribe() {
      return () => {};
    }
  },
};

export const ptySyncContext = {
  PtySyncProvider: ({ children }: { children: ReactNode }) => children,
  usePtySyncSession: () => PTY_SNAPSHOT,
};

export const traceGutter = {
  useTraceGutter: () => ({
    entries: [],
    totalTraceEvents: 0,
    historicalCount: 0,
    liveCount: 0,
    sessionStartTime: null,
    allEvents: [],
  }),
};

export const annotationGutter = {
  getAnchors: () => [],
  useAnnotationGutter: () => ({
    elements: [],
    createBookmark: () => {},
    createComment: () => {},
    deleteBookmark: () => {},
    pendingScrollLine: null,
    sessionAnnotations: [],
  }),
};

export const navigation = {
  DockPointer: class {},
  useDockNavigation: () => ({ navigation: {}, currentDock: null }),
  useSideWindows: () => ({
    windows: EMPTY_WINDOWS,
    active: null,
    open: () => {},
    close: () => {},
    select: () => {},
    toggle: () => {},
  }),
};

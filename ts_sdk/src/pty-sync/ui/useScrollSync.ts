import { useCallback, useSyncExternalStore } from 'react';
import type { Terminal } from '@xterm/xterm';
import type { IXtermAdapter } from '../adapter/XtermAdapter.js';

/** The rows on screen: the first one, how many, and their height. */
export interface VisibleRows {
  viewportY: number;
  rows: number;
  cellHeight: number;
}

/**
 * The rows on screen, read on every render; re-renders when the first one changes.
 *
 * @param term  - live xterm Terminal (null-safe: returns null until mounted)
 * @param adapter - live IXtermAdapter wrapping the same terminal
 * @param live  - false (hidden): does not listen; the next render still has the current position
 */
export function useScrollSync(term: Terminal | null, adapter: IXtermAdapter | null, live = true): VisibleRows | null {
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (!term || !live) return () => {};
      // term.onScroll fires for buffer scrolling (data writes push lines off).
      const disposable = term.onScroll(onChange);

      // The native DOM 'scroll' event on .xterm-viewport fires for user-initiated
      // viewport scrolling (mouse wheel, trackpad, keyboard). xterm v5 does NOT
      // re-emit these through terminal.onScroll, so we must listen here directly.
      const viewport = term.element?.querySelector('.xterm-viewport');
      viewport?.addEventListener('scroll', onChange, { passive: true });

      return () => {
        disposable.dispose();
        viewport?.removeEventListener('scroll', onChange);
      };
    },
    [term, live],
  );
  const firstVisibleRow = () => {
    if (!adapter) return 0;
    const { baseY, viewportY } = adapter.getScrollState();
    return baseY + viewportY;
  };
  const viewportY = useSyncExternalStore(subscribe, firstVisibleRow, firstVisibleRow);
  if (!adapter) return null;
  const { rows, cellHeight } = adapter.getDimensions();
  return { viewportY, rows, cellHeight };
}

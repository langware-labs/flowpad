import type { Terminal as XTerm } from '@xterm/xterm';

/**
 * What the desktop shell reads from this page for its health line and freeze report
 * (electron/main.js): how many terminals are loaded and how much their buffers hold — the
 * part of the page's memory `performance.memory` does not count — and every block of the
 * main thread longer than a second.
 */
const live = new Set<XTerm>();

/** A terminal was created: it holds its buffer until `forgetXterm`. */
export function trackXterm(term: XTerm): void {
  live.add(term);
}

export function forgetXterm(term: XTerm): void {
  live.delete(term);
}

/** xterm keeps 3 x 4 bytes per cell (its `BufferLine` Uint32Array); attributes and overhead come on top. */
const BYTES_PER_CELL = 12;

export function pageHealth(): { terminals: number; terminalLines: number; terminalBufferMB: number } {
  let lines = 0;
  let cells = 0;
  for (const term of live) {
    const n = term.buffer.normal.length;
    lines += n;
    cells += n * term.cols;
  }
  return { terminals: live.size, terminalLines: lines, terminalBufferMB: Math.round((cells * BYTES_PER_CELL) / 1048576) };
}

const LONG_BLOCK_MS = 1000;

/** Answer the shell's health sample, and tell it of every long block. Outside the desktop app only the first applies. */
export function installPageHealth(): void {
  const w = window as unknown as {
    __flowpadPageHealth?: typeof pageHealth;
    electronAPI?: { reportLongTask?: (ms: number) => void };
  };
  w.__flowpadPageHealth = pageHealth;
  const report = w.electronAPI?.reportLongTask;
  if (!report || typeof PerformanceObserver === 'undefined') return;
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) if (entry.duration >= LONG_BLOCK_MS) report(Math.round(entry.duration));
    }).observe({ type: 'longtask' });
  } catch {
    // No long-task support in this browser: the heartbeat still tells a freeze.
  }
}

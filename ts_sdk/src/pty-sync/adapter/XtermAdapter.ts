import type { Terminal, IBufferLine } from '@xterm/xterm';
import type { TerminalDimensions, ScrollState } from '../types.js';
import { RowTextCache } from './RowTextCache.js';

// ─── Interface ───────────────────────────────────────────────────────────────

export interface IXtermAdapter {
  getBufferLength(): number;
  getScrollState(): ScrollState;
  getDimensions(): TerminalDimensions;
  getBufferLine(bufferIndex: number): IBufferLine | null;
  getLineText(bufferIndex: number): string | null;
  bufferIndexToPixelY(bufferIndex: number): number;
  pixelYToBufferIndex(pixelY: number): number;
  /** Scroll the terminal viewport to center on the given buffer row. */
  scrollToRow(bufferRow: number): void;
  /** Scroll the terminal viewport to an absolute fraction [0=top, 1=bottom]. */
  scrollToFraction(fraction: number): void;
  /** Number of rows xterm has evicted from its buffer (matches VT totalScrolledOff). */
  getEvictionOffset(): number;
}

// ─── Live adapter ────────────────────────────────────────────────────────────

export class LiveXtermAdapter implements IXtermAdapter {
  private _evictionOffset = 0;
  private _rowCache: RowTextCache | null = null;
  private _contentVersion = 0;

  constructor(private readonly term: Terminal) {}

  setEvictionOffset(n: number): void { this._evictionOffset = n; }
  getEvictionOffset(): number { return this._evictionOffset; }

  /**
   * Attach a shared row-text cache (owned by PtySyncSession). After
   * attachment, `getLineText` is keyed by `_contentVersion`, which the
   * session bumps via `onContentBump()` whenever the xterm buffer's text
   * may have changed.
   */
  attachRowCache(cache: RowTextCache, contentVersion: number): void {
    this._rowCache = cache;
    this._contentVersion = contentVersion;
  }

  /** Called by PtySyncSession on content-changing bumps. */
  onContentBump(contentVersion: number): void {
    this._contentVersion = contentVersion;
  }

  getBufferLength(): number {
    return this.term.buffer.active.length;
  }

  getScrollState(): ScrollState {
    const buf = this.term.buffer.active;
    return {
      baseY:        buf.baseY,
      viewportY:    buf.viewportY - buf.baseY,
      cursorX:      buf.cursorX,
      cursorY:      buf.cursorY,
      bufferLength: buf.length,
    };
  }

  getDimensions(): TerminalDimensions {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const dims = (this.term as any)._core?.renderService?.dimensions;
    const cellWidth  = dims?.css?.cell?.width  ?? this.term.element!.clientWidth  / this.term.cols;
    const cellHeight = dims?.css?.cell?.height ?? this.term.element!.clientHeight / this.term.rows;

    return {
      cols:                this.term.cols,
      rows:                this.term.rows,
      cellWidth,
      cellHeight,
      viewportPixelHeight: cellHeight * this.term.rows,
    };
  }

  getBufferLine(absRow: number): IBufferLine | null {
    return this.term.buffer.active.getLine(absRow - this._evictionOffset) ?? null;
  }

  getLineText(bufferIndex: number): string | null {
    const compute = (): string | null => {
      const line = this.getBufferLine(bufferIndex);
      return line ? line.translateToString(true) : null;
    };
    return this._rowCache
      ? this._rowCache.getOrCompute(bufferIndex, this._contentVersion, compute)
      : compute();
  }

  bufferIndexToPixelY(absRow: number): number {
    const { baseY, viewportY } = this.getScrollState();
    const { cellHeight } = this.getDimensions();
    const firstVisibleRowLive = baseY + viewportY;
    return (absRow - this._evictionOffset - firstVisibleRowLive) * cellHeight;
  }

  pixelYToBufferIndex(pixelY: number): number {
    const { baseY, viewportY } = this.getScrollState();
    const { cellHeight } = this.getDimensions();
    const firstVisibleRowLive = baseY + viewportY;
    return firstVisibleRowLive + this._evictionOffset + Math.floor(pixelY / cellHeight);
  }

  scrollToRow(absRow: number): void {
    const { baseY, viewportY } = this.getScrollState();
    const { rows } = this.getDimensions();
    const currentFirstRowLive = baseY + viewportY;
    const desiredFirstRowLive = Math.max(0, (absRow - this._evictionOffset) - Math.floor(rows / 2));
    const lineDelta = desiredFirstRowLive - currentFirstRowLive;
    if (lineDelta !== 0) this.term.scrollLines(lineDelta);
  }

  scrollToFraction(fraction: number): void {
    const viewport = this.term.element?.querySelector('.xterm-viewport') as HTMLElement | null;
    if (!viewport) return;
    const { baseY } = this.getScrollState();
    const { cellHeight } = this.getDimensions();
    viewport.scrollTop = Math.max(0, Math.min(1, fraction)) * baseY * cellHeight;
  }
}

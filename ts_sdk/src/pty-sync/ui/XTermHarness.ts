import type { Terminal, IMarker, IDecoration } from '@xterm/xterm';

// ─── XTermHarness ─────────────────────────────────────────────────────────────

interface CommentDecoration {
  marker:     IMarker;
  decoration: IDecoration;
}

export class XTermHarness {
  private _hoverDecoration: CommentDecoration | null = null;

  constructor(private readonly term: Terminal) {}

  /**
   * Show or clear a hover highlight decoration spanning the full row.
   * Call with absRow to highlight, null to clear.
   */
  setHoverHighlight(absRow: number | null, evictionOffset: number): void {
    if (this._hoverDecoration) {
      this._hoverDecoration.decoration.dispose();
      this._hoverDecoration.marker.dispose();
      this._hoverDecoration = null;
    }
    if (absRow === null) return;

    const buf = this.term.buffer.active;
    const cursorAbs = buf.baseY + buf.cursorY;
    const liveRow = absRow - evictionOffset;
    const yOffset = liveRow - cursorAbs;

    const marker = this.term.registerMarker(yOffset);
    if (!marker || marker.line === -1) return;

    const decoration = this.term.registerDecoration({
      marker,
      x: 0,
      width: this.term.cols,
      layer: 'bottom',
    });
    if (!decoration) { marker.dispose(); return; }

    decoration.onRender(el => {
      el.style.background    = 'rgba(255,255,255,0.06)';
      el.style.pointerEvents = 'none';
      el.style.boxSizing     = 'border-box';
      el.style.display       = 'flex';
      el.style.alignItems    = 'center';
      el.style.justifyContent = 'flex-end';
      el.style.paddingRight  = '4px';
      el.style.fontSize      = '10px';
      el.style.fontFamily    = 'monospace';
      el.style.color         = 'rgba(255,255,255,0.3)';
      el.textContent         = String(absRow);
    });

    this._hoverDecoration = { marker, decoration };
  }

  /** Clear the terminal text selection. */
  clearSelection(): void {
    this.term.clearSelection();
  }

  /** Dispose the hover decoration. */
  destroy(): void {
    if (this._hoverDecoration) {
      this._hoverDecoration.decoration.dispose();
      this._hoverDecoration.marker.dispose();
      this._hoverDecoration = null;
    }
  }
}

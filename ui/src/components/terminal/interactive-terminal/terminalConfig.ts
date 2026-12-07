/**
 * Single source of truth for xterm visual config + viewport-size estimates.
 *
 * The xterm constructor in InteractiveTerminal/ShellTerminal reads
 * FONT_FAMILY and FONT_SIZE_PX. The terminal panel uses estimateCols/Rows to
 * seed a NEW PTY's initial winsize close to the actual rendered grid, so the
 * worker's first paint isn't wrapped at 80 cols on a wide viewport. It is a
 * spawn seed only: it ignores sidebars and side panels, so it must never be
 * asserted on a live PTY — the view's shell.resize(term.cols, term.rows) after
 * fit.fit() is the authoritative size, and every attach asserts that.
 */

import { instancePreferences, PREF_REGISTRY, PrefKey } from '@sdk';
import { HAS_RTL, RTL } from '@src/lib/rtl';
import type { WorkerCliVendor } from './process-cli-presentation';

export const FONT_FAMILY = '"Cascadia Code", "Fira Code", "JetBrains Mono", Menlo, Monaco, "Courier New", monospace';

export const FONT_SIZE_PX = 14;

/**
 * Restore the character-grid contract for RTL text, for the PTY apps that need it.
 *
 * Some PTY apps compensate for bidi-less terminals by emitting Hebrew/Arabic
 * pre-reversed into VISUAL order (Claude Code does this on Windows, matching
 * Windows Terminal/conhost, which paint cells strictly left-to-right). xterm's
 * DOM renderer breaks that contract: row spans are real DOM text, so the
 * browser's Unicode bidi algorithm reorders the RTL run a SECOND time and the
 * words/letters display in reverse reading order. The class toggled here
 * (styled in styles/xterm.css) forces glyphs to paint in buffer order.
 *
 * The contract is a property of the APP as much as of the host, and the two
 * are independent:
 *
 *              macOS                     Windows
 *   claude     logical → browser bidi    pre-reversed → buffer order
 *   codex      logical → browser bidi    logical → browser bidi
 *
 * codex links `unicode-width` but no bidi crate and has no reordering path, so
 * it emits logical order everywhere; painting it in buffer order puts letters
 * AND words left-to-right. Deciding from `navigator.platform` alone therefore
 * has to get one of the two apps wrong on Windows.
 *
 * Only apps PROVEN to pre-reverse are listed below — everything else, known or
 * unknown, gets the browser's bidi algorithm, which is what a program emitting
 * logical order needs. Don't add a vendor here without a capture from that app
 * on Windows showing pre-reversed bytes.
 *
 * Client platform stays the proxy for the PTY host platform: the desktop
 * provider always spawns PTYs on the machine the UI runs on.
 */
export function applyRtlGridContract(container: HTMLElement, vendor: WorkerCliVendor): void {
  const isWindows = navigator.platform.toLowerCase().includes('win');
  container.classList.toggle('xterm-rtl-grid', isWindows && vendor === 'claude');
}

/**
 * A row stored in visual (screen) order back in the order it was written: reversed, then each
 * left-to-right run (words, numbers, a URL) turned back and each bracket mirrored. A row with no
 * right-to-left letter is returned as is.
 */
export function visualToLogical(row: string): string {
  if (!HAS_RTL.test(row)) return row;
  const brackets = '()[]{}<>';
  return [...row]
    .reverse()
    .join('')
    .replace(new RegExp(`[A-Za-z0-9](?:[^${RTL}]*[A-Za-z0-9])?|[()[\\]{}<>]`, 'g'), (run) => {
      const b = brackets.indexOf(run);
      return b >= 0 ? brackets[b ^ 1] : [...run].reverse().join('');
    });
}

/**
 * Honor OSC 52 clipboard WRITES from PTY apps.
 *
 * TUIs that own their text selection (Claude Code's renderer, tmux, neovim)
 * copy by emitting `OSC 52 ; Pc ; <base64> ST` — they never see the host
 * clipboard directly. Every mainstream terminal (Windows Terminal, PyCharm,
 * iTerm2) applies it; xterm.js only does so via an addon, so without this
 * handler a Ctrl+C inside such a TUI is silently dropped and a later Ctrl+V
 * pastes stale clipboard content.
 *
 * Reads (`Pd = ?`) are deliberately NOT answered — responding would let any
 * PTY app exfiltrate the user's clipboard. Returning true still consumes the
 * sequence so it can't leak into the buffer as garbage.
 */
export function registerOsc52ClipboardWrite(term: {
  parser: { registerOscHandler(ident: number, cb: (data: string) => boolean): unknown };
}): void {
  term.parser.registerOscHandler(52, (data: string) => {
    const semi = data.indexOf(';');
    if (semi === -1) return true;
    const payload = data.slice(semi + 1);
    if (payload === '?') return true; // clipboard read — not supported
    try {
      const bytes = Uint8Array.from(atob(payload), (ch) => ch.charCodeAt(0));
      const text = new TextDecoder().decode(bytes);
      if (text) void navigator.clipboard.writeText(text).catch(() => {});
    } catch {
      // malformed base64 — consume and ignore
    }
    return true;
  });
}

// Empirical ratios for monospace at this font size — accurate enough that the
// post-mount fit.fit() rarely changes by more than ±2 cols.
const CELL_WIDTH_RATIO = 0.6; // Cascadia at 14px renders ~8.4 px/char
const LINE_HEIGHT_RATIO = 1.3; // xterm default

// Rough budget for chrome around the terminal pane in /dock/shell:
// left sidebar + column gutters ≈ 200 px, top/bottom bars ≈ 100 px.
// The fit.fit() call after mount is what actually places the terminal —
// this is just a seed so Claude doesn't paint at 80 cols on a 1900px screen.
const RESERVED_X_PX = 200;
const RESERVED_Y_PX = 100;

const cellW = FONT_SIZE_PX * CELL_WIDTH_RATIO;
const cellH = FONT_SIZE_PX * LINE_HEIGHT_RATIO;

/** Best-guess column count for a window of `innerWidth` px. */
export function estimateCols(innerWidth: number): number {
  return Math.max(80, Math.floor((innerWidth - RESERVED_X_PX) / cellW));
}

/** Best-guess row count for a window of `innerHeight` px. */
export function estimateRows(innerHeight: number): number {
  return Math.max(24, Math.floor((innerHeight - RESERVED_Y_PX) / cellH));
}


/** The options every terminal view opens its xterm with; each passes its own `scrollback`. */
export const XTERM_BASE_OPTIONS = {
  convertEol: true,
  // A blinking cursor restarts on every key: xterm toggles a class on the terminal, the browser owes a
  // frame for it, and the echo waits for that frame (key to screen 21 ms; 10 ms steady, as VS Code ships).
  cursorBlink: false,
  scrollOnUserInput: true,
  disableStdin: false,
  cursorStyle: 'block',
  fontFamily: FONT_FAMILY,
  fontSize: FONT_SIZE_PX,
  fontWeight: '400',
  fontWeightBold: '700',
  allowTransparency: true,
  allowProposedApi: true,
} as const;

/** A full 133-column terminal holds ~27 MB at 10,000 lines and ~114 MB at 50,000 (xterm 5.5), and every open
 *  terminal tab stays mounted. */
export const DEFAULT_SCROLLBACK_LINES = Number(PREF_REGISTRY[PrefKey.SCROLLBACK_LINES].defaultValue);
const MIN_SCROLLBACK_LINES = 1_000;
const MAX_SCROLLBACK_LINES = 100_000;

/** The "Terminal scrollback lines" setting for a terminal mounted now, kept to its stated range. */
export function terminalScrollback(): number {
  const raw = Number(instancePreferences.get(PrefKey.SCROLLBACK_LINES));
  if (!Number.isFinite(raw) || raw <= 0) return DEFAULT_SCROLLBACK_LINES;
  return Math.min(MAX_SCROLLBACK_LINES, Math.max(MIN_SCROLLBACK_LINES, Math.round(raw)));
}

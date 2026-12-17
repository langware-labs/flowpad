/**
 * Terminal scrollback setting backed by `@sdk` preferences.
 *
 * Kept separate from `terminalConfig.ts` so `terminalConfig.ts` stays free of
 * `@sdk` runtime imports (see docs/breadcrumbs/terminal_config_no_sdk_import.md).
 */

import { instancePreferences, PREF_REGISTRY, PrefKey } from '@sdk';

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

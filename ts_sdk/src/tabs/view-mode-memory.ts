import type { ITab } from '../entities/tab';

/** Saved tab state wins over a stale process cache or an old address in history.
 * Legacy tabs had no session_mode, but the host flag is still authoritative. */
export function savedSessionMode(
  tab: Pick<ITab, 'session_mode' | 'vibe_mode'> | null,
  process?: { last_mode?: string | null; pty_mode?: boolean } | null,
): string | null {
  if (tab?.session_mode) return tab.session_mode;
  if (tab?.vibe_mode === 'on') return 'vibe';
  const mode = process?.last_mode;
  if (mode === 'vibe' && tab?.vibe_mode === 'off') return process?.pty_mode === false ? 'standard' : 'advanced';
  return mode ?? null;
}

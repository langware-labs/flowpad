import { expect, type Page } from '@playwright/test';

export type QaViewMode = 'vibe' | 'standard' | 'advanced' | 'dev';

/** Placeholder base for parsing a relative app path. One definition, so the
 *  convention (and any future real host) lives in a single place. */
const PATH_BASE = 'http://flowpad.test';

/** The pathname of a relative app path, ignoring query and hash. */
export function toPathname(path: string): string {
  return new URL(path, PATH_BASE).pathname;
}

/**
 * Put view mode on the dock URL. Only a session dock (`shell`,
 * `vibe`) or a child its workspace hosts carries it (docs/viewmodes.md,
 * `DockPointer.carriesViewMode`); every other page drops it and shows Vibe.
 */
export function withViewMode(path: string, mode: QaViewMode): string {
  const url = new URL(path, PATH_BASE);
  url.searchParams.set('viewMode', mode);
  return `${url.pathname}${url.search}${url.hash}`;
}

/** The rail switch's `data-tag` while it offers this mode (`MODE_TAGS`). */
const OFFERS: Record<QaViewMode, string> = { vibe: 'ViewModeVibe', standard: 'ViewModeChat', advanced: 'ViewModeTerminal', dev: 'ViewModeTerminal' };

/**
 * Select a mode through the session's own switch (the only mode control: a mode
 * belongs to a session tab) and wait for its URL-backed state to commit. On a
 * page that is not a session there is nothing to select — pages have one look —
 * so this is a no-op there.
 *
 * The switch has two parts: Vibe is the workspace layout (on / off, in the
 * session bar), Terminal | Chat is what the session runs as (the rail's one
 * button, which offers the other one). Inside the workspace a Terminal or Chat
 * pick changes the pane and not the address, so a Terminal or Chat TAB is
 * reached by leaving the workspace first.
 */
export async function selectViewMode(page: Page, mode: QaViewMode): Promise<void> {
  const rail = page.locator('[data-testid="session-surface-rail-button"]:visible').first();
  const vibe = page.locator('[data-testid="vibe-switch"]:visible').first();
  if (!(await vibe.isVisible().catch(() => false))) return;
  const inVibe = (await vibe.getAttribute('aria-pressed')) === 'true';
  if (mode === 'vibe') {
    if (!inVibe) await vibe.click();
  } else {
    if (inVibe) {
      await vibe.click();
      await expect(vibe).toHaveAttribute('aria-pressed', 'false');
    }
    if ((await rail.getAttribute('data-tag')) === OFFERS[mode]) await rail.click();
  }
  await expect(page.locator('html')).toHaveAttribute('data-view', mode === 'dev' ? 'advanced' : mode);
}

import { readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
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

/**
 * Select a mode through the session's own switch (the only mode control: a mode
 * belongs to a session tab) and wait for its URL-backed state to commit. On a
 * page that is not a session there is nothing to select — pages have one look —
 * so this is a no-op there.
 *
 * The switch has two parts: Vibe is the workspace layout (on / off, in the
 * session bar), Chat | Terminal is what the session runs as (the pair in the
 * bottom ribbon; in Vibe's chat, in the composer). Inside the workspace a Terminal or Chat
 * pick changes the pane and not the address, so a Terminal or Chat TAB is
 * reached by leaving the workspace first.
 */
export async function selectViewMode(page: Page, mode: QaViewMode): Promise<void> {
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
    const segment = page
      .locator(`[data-testid="session-surface-${mode === 'standard' ? 'chat' : 'terminal'}"]:visible`)
      .first();
    if ((await segment.getAttribute('aria-checked')) !== 'true') await segment.click();
  }
  await expect(page.locator('html')).toHaveAttribute('data-view', mode === 'dev' ? 'advanced' : mode);
}

/**
 * Forget the Chat | Terminal pick new chats open in, once the spec's pages are closed: a spec that
 * picks Chat would otherwise make the next spec's openers start a chat where it expects a terminal.
 * The app has no "unpick", so the instance's own preferences file is edited.
 */
export function forgetNewChatMode(): void {
  const file = join(homedir(), '.flow', 'instances', process.env.FLOW_INSTANCE || 'prod', 'preferences.json');
  const saved = JSON.parse(readFileSync(file, 'utf8')) as Record<string, unknown>;
  delete saved['preferences.terminal.new_session_mode'];
  writeFileSync(file, JSON.stringify(saved, null, 2));
}

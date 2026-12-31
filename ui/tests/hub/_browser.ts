/**
 * Playwright harness for two-instance REAL-UI hub tests (the share matrix).
 *
 * One headless Chromium, one page per named instance (dev-1, dev-2, …) pointed
 * at that instance's Vite frontend (port from `.env.<name>.local`). Each page
 * collects console errors through the run; `realConsoleErrors` applies the
 * manual_regression noise filter so scenarios can assert a clean console after
 * opening a shared asset.
 *
 * Drivers cover the canonical share template end-to-end:
 *   driveShareDialog       — contact → conversation row → Share → success
 *   openAssignedConversationInUI — receiver syncs + opens its assignment
 *   openConversation       — /dock/conversation/<id>
 *   replyInComposer        — type into "Reply to sender…" + click Send
 */
import { chromium, type Browser, type Page } from 'playwright';
import { syncAssignedConversationAt } from './_hub';
import { readEnvFile } from './_instances';
import { adjusted } from '../adjustableTimeout';

export interface InstancePage {
  name: string;
  feUrl: string;
  /** The instance's backend base (http://localhost:<LOCAL_SERVER_PORT>). */
  apiUrl: string;
  page: Page;
  consoleErrors: string[];
}

export async function launchBrowser(): Promise<Browser> {
  // Headed on demand: a journey test is also the demo of that journey, and a
  // human watching it run is the only way to judge whether the experience is
  // any good. `slowMo` makes the steps followable rather than a flicker.
  const headed = process.env.FLOWPAD_TEST_HEADED === '1';
  return chromium.launch({ headless: !headed, slowMo: headed ? 120 : 0 });
}

/** Open a page on the instance's frontend and start collecting console errors. */
export async function openInstancePage(browser: Browser, name: string): Promise<InstancePage> {
  const env = await readEnvFile(name);
  const fePort = env.VITE_PORT;
  if (!fePort) {
    throw new Error(`instance '${name}' has no VITE_PORT in .env.${name}.local — launch it first`);
  }
  const feUrl = `http://localhost:${fePort}`;
  const apiUrl = `http://localhost:${env.LOCAL_SERVER_PORT}`;
  const page = await browser.newPage();
  // A cold dev-server load of the bundle takes ~25 s on a slow host: Playwright's 30 s default navigation cap widens with ADJUSTABLE_TIMEOUT.
  page.setDefaultNavigationTimeout(adjusted(30_000));
  const consoleErrors: string[] = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => consoleErrors.push(`pageerror: ${err.message}`));
  await page.goto(feUrl, { waitUntil: 'domcontentloaded' });
  // `domcontentloaded` fires BEFORE React mounts. `useDockNavigation` publishes
  // `window.navigation` during render, which is still too early: concurrent
  // React can yield before the commit that activates React Router's navigate
  // function. Calling the published action in that gap is a silent no-op. The
  // root page marker proves the commit completed; appReady proves SDK bootstrap
  // completed. Keep all three checks in this one existing readiness gate.
  await page
    .waitForFunction(
      () =>
        window.appReady === true &&
        document.querySelector('[data-testid="flow-page"]') !== null &&
        typeof (window as unknown as { navigation?: { openShellProcess?: unknown } }).navigation?.openShellProcess ===
        'function',
      undefined,
      { timeout: adjusted(30_000) },
    )
    .catch(() => {
      /* leave the race visible to the caller's own assertions if the app never mounts */
    });
  return { name, feUrl, apiUrl, page, consoleErrors };
}

/** The manual_regression noise filter: infra chatter that isn't an app bug. */
export function realConsoleErrors(errors: string[]): string[] {
  return errors.filter(
    (e) =>
      !e.includes('ResizeObserver') &&
      !e.includes('favicon') &&
      !e.includes('404') &&
      !e.includes('user-') &&
      !e.includes('WebSocket') &&
      !e.includes('net::ERR_') &&
      !e.includes('Failed to load resource'),
  );
}

/** Reset an instance page's console-error collection (between scenario steps). */
export function resetConsoleErrors(inst: InstancePage): void {
  inst.consoleErrors.length = 0;
}

export interface ShareDialogOptions {
  /** Recipient email typed into the contact picker. */
  recipientEmail: string;
  /** Optional note text. */
  note?: string;
  /** Optional explicit conversation title. */
  title?: string;
  /** Pick an existing conversation row by id instead of "Start new". */
  existingConversationId?: string;
}

/**
 * Drive an OPEN ShareToConversationDialog through contact → row → submit →
 * success. The caller is responsible for clicking the entry point that opens
 * the dialog. Returns once the success screen ("Shared") is visible.
 */
export async function driveShareDialog(page: Page, opts: ShareDialogOptions): Promise<void> {
  const dialog = page.getByTestId('share-to-conversation-dialog');
  await dialog.waitFor({ state: 'visible', timeout: adjusted(10_000) });

  // The testid sits on the <input> itself (ContactPicker forwards it). The
  // Radix dialog's open animation + focus trap swallow keystrokes for a beat
  // after open — click, settle, type, and verify the value landed.
  const contact = dialog.getByTestId('share-contact-picker');
  await contact.click();
  await page.waitForTimeout(500);
  await contact.pressSequentially(opts.recipientEmail, { delay: 15 });
  if ((await contact.inputValue()) !== opts.recipientEmail) {
    await contact.fill(opts.recipientEmail);
  }
  await contact.press('Enter');

  if (opts.title !== undefined) {
    await dialog.getByTestId('share-title-input').fill(opts.title);
  }
  if (opts.note !== undefined) {
    // The note field opens from "Add note".
    const note = dialog.getByTestId('share-note-input');
    if (!(await note.isVisible())) await dialog.getByTestId('share-add-note').click();
    await note.fill(opts.note);
  }

  // The conversation list sits in a collapsed "Recent conversations" section; open it first.
  const recent = dialog.getByTestId('share-recent-conversations');
  if (!(await recent.evaluate((el) => (el as HTMLDetailsElement).open))) {
    await recent.locator('summary').click();
  }
  await dialog.getByTestId('share-conversation-list').waitFor({ timeout: adjusted(10_000) });
  if (opts.existingConversationId) {
    await dialog.getByTestId(`share-conv-row-${opts.existingConversationId}`).click();
  } else {
    await dialog.getByTestId('share-conv-row-new').click();
  }

  await dialog.getByTestId('share-submit').click();

  // Success is the "Shared" screen. But a markdown-backed asset editor
  // (workflow/skill/plan via MarkdownEditor) can briefly re-render its host to
  // null when the just-shared entity reloads over WS, unmounting the dialog
  // mid-success. That unmount is NOT a share failure — the POSTs already
  // landed (the receiver's accept step is the real source of truth). So treat
  // EITHER the success screen OR the dialog detaching as a dispatched share;
  // only a dialog that stays open showing the form is a genuine failure.
  const status = dialog.getByTestId('share-status');
  const deadline = Date.now() + 25_000;
  for (;;) {
    if (await status.isVisible().catch(() => false)) return;
    if (!(await dialog.isVisible().catch(() => false))) return; // host unmounted it
    if (Date.now() > deadline) {
      const state = await dialog
        .innerText()
        .then((t) => t.replace(/\n+/g, ' | ').slice(0, 500))
        .catch(() => '(dialog gone)');
      throw new Error(`share did not dispatch (dialog still on the form). State: ${state}`);
    }
    await page.waitForTimeout(500);
  }
}

/** Materialize one immediately assigned conversation, then open it URL-first. */
export async function openAssignedConversationInUI(
  inst: InstancePage,
  conversationId: string,
): Promise<void> {
  await syncAssignedConversationAt(`${inst.apiUrl}/api/v1`, conversationId, inst.name);
  await openConversation(inst, conversationId);
}

/** Open a conversation as a click in the app does. Only a page whose app is not up is loaded: a load makes the
 *  Vite dev server send the whole module graph again, which alone can take a test's budget. */
export async function openConversation(inst: InstancePage, conversationId: string): Promise<void> {
  const target = `/dock/conversation/${conversationId}`;
  // The message bubbles that must leave the screen, or null when the app is not up.
  const leaving = await inst.page.evaluate(
    ({ target, pointer }) => {
      const { navigation } = window as unknown as {
        navigation?: {
          openDock(dock: { viewType: string; pointer: string }, extra: undefined, opts: { topLevel: boolean }): void;
        };
      };
      if (window.appReady !== true || !navigation) return null;
      const bubbles =
        window.location.pathname === target
          ? []
          : Array.from(document.querySelectorAll<HTMLElement>('[data-testid^="message-bubble-"]'))
              .map((el) => el.dataset.testid ?? '')
              .filter((id) => /^message-bubble-[0-9a-f-]{36}$/.test(id)); // not a bubble's own buttons
      // topLevel: as the deep link below, never a child of the Vibe session on screen.
      navigation.openDock({ viewType: 'conversation', pointer }, undefined, { topLevel: true });
      return bubbles;
    },
    { target, pointer: conversationId },
  );
  if (leaving === null) {
    // An app still starting on this very page is not started over.
    if (new URL(inst.page.url()).pathname === target) return;
    await inst.page.goto(`${inst.feUrl}${target}?viewMode=advanced`, { waitUntil: 'domcontentloaded' });
    return;
  }
  // The last conversation stays on screen until the new one draws. A forwarded message has the same text in
  // both, so its bubbles must be gone before a caller looks for that text.
  await inst.page.waitForFunction(
    (bubbles) => !bubbles.some((id) => document.querySelector(`[data-testid="${id}"]`)),
    leaving,
  );
}

/**
 * Receiver-side: map an incoming (remote) conversation to a fresh, EMPTY project
 * and wait for the mapping to persist. Attachment downloads materialize assets
 * under the conversation's project, and a shared-asset chip opens that project's
 * view — mapping to a big existing project makes the project tree + editor load
 * eat the open budget, while the UI picker's optimistic PUT races the next
 * download. A dedicated empty project keeps the open fast and deterministic.
 * Mechanics use the instance's backend API (same `inst.apiUrl` probe
 * `openAssignedConversationInUI` uses) — no browser injection. Returns the project dir.
 */
export async function mapConversationToProject(inst: InstancePage, conversationId: string): Promise<string> {
  const { mkdtempSync } = await import('node:fs');
  const os = await import('node:os');
  const nodePath = await import('node:path');
  const dir = mkdtempSync(nodePath.join(os.tmpdir(), 'flowpad-mx-'));
  const created = await fetch(`${inst.apiUrl}/api/v1/graph/project`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: nodePath.basename(dir), fs_storage_mount_path: dir }),
  }).then((r) => r.json());
  const projectId = created?.data?.id as string;
  await fetch(`${inst.apiUrl}/api/v1/graph/conversation/${conversationId}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: projectId }),
  });
  for (let i = 0; i < 40; i++) {
    const r = await fetch(`${inst.apiUrl}/api/v1/graph/conversation/${conversationId}`)
      .then((x) => x.json())
      .catch(() => null);
    if (r?.data?.project_id === projectId) break;
    await inst.page.waitForTimeout(250);
  }
  return dir;
}

/** Type into the conversation composer ("Reply to sender…") and send. Enter
 *  submits (the composer's keydown handler), which avoids the duplicate
 *  Send-button selector when a draft composer is also mounted. */
export async function replyInComposer(inst: InstancePage, text: string): Promise<void> {
  const composer = inst.page.getByPlaceholder('Reply to sender…');
  await composer.waitFor({ state: 'visible', timeout: adjusted(15_000) });
  await composer.fill(text);
  await composer.press('Enter');
}

/** Wait until the given text is visible somewhere in the conversation view. */
export async function waitForMessageText(inst: InstancePage, text: string, timeoutMs = 25_000): Promise<void> {
  await inst.page.getByText(text, { exact: false }).first().waitFor({ timeout: timeoutMs });
}

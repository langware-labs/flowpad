/**
 * Two-browser realtime conversation helpers.
 *
 * The flowpad-oss instance (alice, UI :4098, backend :9008) and the
 * flowpad-app instance (bob, UI :4097, backend :9007) each run their own
 * UI + local backend. Both backends must be cloud-logged-in to the local
 * hub at :8093 and both hub WS bridges must be connected before these
 * helpers can drive a hub-mirrored conversation.
 *
 * The bare selectors come from MessageBubble.tsx (`message-bubble-<id>`),
 * MessageComposer.tsx (Send button title="Send", reply textarea
 * placeholder="Reply to sender…"), NewConversationDialog.tsx (testids
 * `new-conversation-dialog`, `participant-input`, `initial-message-input`)
 * and the home-landing "Start conversation" button by text.
 */
import { type Browser, type BrowserContext, type Locator, type Page, expect } from '@playwright/test';
import { adjusted } from '../adjustableTimeout';

export interface InstanceConfig {
  /** Display label used in console output, e.g. "alice". */
  name: string;
  /** UI dev-server origin, e.g. "http://localhost:4098". */
  uiUrl: string;
  /** Local backend HTTP origin, e.g. "http://localhost:9008". */
  backendUrl: string;
}

export const ALICE: InstanceConfig = {
  name: 'alice',
  uiUrl: process.env.ALICE_UI_URL || 'http://localhost:4098',
  backendUrl: process.env.ALICE_BACKEND_URL || 'http://localhost:9008',
};

export const BOB: InstanceConfig = {
  name: 'bob',
  uiUrl: process.env.BOB_UI_URL || 'http://localhost:4097',
  backendUrl: process.env.BOB_BACKEND_URL || 'http://localhost:9007',
};

export const HUB_URL = process.env.FLOWPAD_HUB_URL || 'http://localhost:8093';

/**
 * Hard preconditions: both backends must respond to /health, both must report
 * cloud-logged-in, and the local hub must be up. Each probe times out fast so
 * a missing service surfaces as a clear ~3s failure, not a hung test.
 */
export async function assertPreconditions() {
  const checks: Array<[string, string]> = [
    [`${HUB_URL}/api/v1/health/status`, 'hub'],
    [`${ALICE.backendUrl}/api/v1/health/status`, 'alice backend'],
    [`${BOB.backendUrl}/api/v1/health/status`, 'bob backend'],
  ];
  for (const [url, label] of checks) {
    const r = await fetch(url, { signal: AbortSignal.timeout(1500) }).catch((e) => {
      throw new Error(`${label} unreachable at ${url}: ${e}`);
    });
    if (!r.ok) throw new Error(`${label} /health returned ${r.status}`);
  }
  for (const inst of [ALICE, BOB]) {
    const r = await fetch(`${inst.backendUrl}/api/v1/cloud/status`, {
      signal: AbortSignal.timeout(1500),
    });
    const body = (await r.json()) as {
      data?: { logged_in?: boolean; hub_ws_connected?: boolean };
    };
    if (!body.data?.logged_in) {
      throw new Error(
        `${inst.name} not cloud-logged-in — call POST ${inst.backendUrl}/api/v1/cloud/login (env-mode auto-login) first`,
      );
    }
    if (!body.data?.hub_ws_connected) {
      throw new Error(`${inst.name} hub WS bridge not connected`);
    }
  }
}

/** Open a fresh BrowserContext + Page tuned for one instance. */
export async function openInstance(browser: Browser, inst: InstanceConfig): Promise<{ ctx: BrowserContext; page: Page }> {
  const ctx = await browser.newContext({ baseURL: inst.uiUrl });
  const page = await ctx.newPage();
  await page.addInitScript(() => {
    // Suppress one-time onboarding modals so home-landing buttons are pointer-clickable.
    localStorage.setItem('llm-setup-modal-seen', 'true');
  });
  return { ctx, page };
}

/** The Stream Inbox's "New conversation" button: there whatever `/` shows (the main landing,
 *  or Project Home once a project is selected — which has no conversations strip). */
const NEW_CONVERSATION = 'stream-inbox-new-conversation-button';

/**
 * How long a cold load of the app may take until it is usable. The dev server sends ~1,700 unbundled
 * modules on EVERY full load (``vite.config.ts`` rules out 304s), measured at 6-10 s on the QA host: more
 * than the 5 s action / navigation caps, which are sized for an app that is already open. Loading is setup,
 * not what these specs time, so only a cold load gets this (twice the slowest measured); everything after
 * it keeps the config's caps.
 */
const COLD_BOOT_MS = 20_000;

/** A setup hook that loads the app: the cold load, plus opening the browser context and the preconditions,
 *  which the 10 s test budget a hook gets by default leaves no room for. */
export const BOOT_HOOK_MS = COLD_BOOT_MS + 10_000;

/** Load the app into a page from scratch and wait until ``ready`` is on screen. */
export async function bootApp(page: Page, url: string, ready: Locator) {
  // ``commit``: the wait for ``ready`` covers the whole load, under one budget.
  await page.goto(url, { waitUntil: 'commit' });
  await ready.waitFor({ state: 'visible', timeout: adjusted(COLD_BOOT_MS) });
}

/** Reload the whole app (after a backend restart): a cold load, so the cold-load budget. */
export async function reloadApp(page: Page) {
  await page.reload({ timeout: adjusted(COLD_BOOT_MS) });
}

/** Change the URL inside the running app, as a click does: the router loads it, nothing is reloaded. */
export async function navigateInApp(page: Page, path: string) {
  await page.evaluate((to) => {
    window.history.pushState({}, '', to);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, path);
}

/** Load the STANDARD Stream Inbox from scratch and wait for its "New conversation" button. */
export async function gotoHome(page: Page) {
  await bootApp(page, '/dock/stream_inbox?viewMode=standard', page.getByTestId(NEW_CONVERSATION));
}

/**
 * Drive alice's home-landing "Start conversation" dialog → create a hub-mirrored
 * conversation that includes bob as participant. Returns the new conversation id
 * parsed from the URL after Create succeeds.
 *
 * The flow exercised is exactly the pure-UI path the human would walk:
 *   1. click the Stream Inbox's "New conversation" button
 *   2. type bob's email into the participants input, press Enter to add
 *   3. type the initial message
 *   4. click "Create"
 *   5. wait for navigation to /dock/conversation/<id>
 */
export async function startConversationViaUi(
  alicePage: Page,
  bobEmail: string,
  initialMessage: string,
  opts: { onHome?: boolean } = {},
): Promise<string> {
  // ``onHome``: the caller already loaded the home landing on this page, so
  // don't reload the whole dev bundle a second time.
  if (!opts.onHome) await gotoHome(alicePage);
  await alicePage.getByTestId(NEW_CONVERSATION).click();

  const dialog = alicePage.getByTestId('new-conversation-dialog');
  await dialog.waitFor({ state: 'visible' });

  const participantInput = dialog.getByTestId('participant-input');
  await participantInput.click();
  await participantInput.fill(bobEmail);
  await participantInput.press('Enter');

  const messageInput = dialog.getByTestId('initial-message-input');
  await messageInput.fill(initialMessage);

  // The dialog's Create button is the second of two visible buttons (Cancel + Create).
  await dialog.getByRole('button', { name: 'Create' }).click();

  // After create, FE navigates to /dock/conversation/<id>. We wait on the URL
  // rather than the bubble so we surface a navigation failure fast.
  await alicePage.waitForURL(/\/dock\/conversation\/[0-9a-f-]+/, { timeout: adjusted(8_000) });
  const match = alicePage.url().match(/\/dock\/conversation\/([0-9a-f-]+)/);
  if (!match) throw new Error(`Failed to extract conversation id from ${alicePage.url()}`);
  return match[1];
}

/** Send a reply via the composer on whichever side is driving. */
export async function sendReplyViaUi(page: Page, text: string): Promise<{ sentAt: number }> {
  const textarea = page.locator('textarea[placeholder^="Reply to sender"]');
  await textarea.fill(text);
  // Scope to the composer's send button — the other ``title="Send"`` is the
  // entity-execution panel's button (data-testid="entity-execution-send").
  const sendBtn = page.locator('button[title="Send"]:not([data-testid])');
  await expect(sendBtn).toBeEnabled({ timeout: adjusted(1_000) });
  const sentAt = Date.now();
  await sendBtn.click();
  return { sentAt };
}

/**
 * Wait until a visible bubble whose body text equals `expected` is in the DOM.
 * Returns the time of arrival (Date.now()). Fails fast — bubbles that don't
 * land within `timeoutMs` raise instead of stalling the test.
 *
 * Checked every animation frame IN the page, not with ``locator.waitFor``:
 * Playwright's locator polling backs off to 500 ms steps, so a bubble that
 * rendered at +600 ms read as +815…1100 ms — the stopwatch, not the app, was
 * eating the realtime SLO (DOM MutationObserver vs waitFor, QC 2026-10-01).
 */
export async function waitForBubbleText(page: Page, expected: string, timeoutMs = 2_000): Promise<number> {
  await page.waitForFunction(
    (text) =>
      Array.from(document.querySelectorAll('[data-testid^="message-bubble-"]')).some((bubble) =>
        Array.from(bubble.querySelectorAll('.text-sm:not(.font-semibold)')).some(
          (el) => el.textContent?.trim() === text && (el as HTMLElement).getClientRects().length > 0,
        ),
      ),
    expected,
    { polling: 'raf', timeout: timeoutMs },
  );
  return Date.now();
}

/**
 * Wait until the sender-side bubble matching `text` shows the given receipt
 * status. Receipts on the sender side: Sent → Delivered → Read.
 */
export async function waitForReceipt(
  page: Page,
  text: string,
  status: 'Sent' | 'Delivered' | 'Read',
  timeoutMs = 2_000,
): Promise<number> {
  const bubble = page
    .locator('[data-testid^="message-bubble-"]')
    .filter({ has: page.locator(`.text-sm:not(.font-semibold):text-is("${text}")`) });
  await bubble
    .locator(`span[title="${status}"]`)
    .first()
    .waitFor({ state: 'visible', timeout: timeoutMs });
  return Date.now();
}

/**
 * Put a page on /dock/conversation/<id> and wait until the composer is mounted AND the feed has
 * rendered its first bubble. The composer appears while the dev build's boot burst is still in
 * flight; the feed rendering a message proves the conversation's messages loaded, which is what every
 * later step reads. (Network-idle is not a usable signal here: the page keeps watch requests alive.)
 *
 * Only a fresh page loads the app; an open one moves inside it (or stays, when already there), as a
 * person would. A full reload per step costs the whole dev bundle each time (``COLD_BOOT_MS``).
 */
export async function gotoConversation(page: Page, convId: string) {
  const path = `/dock/conversation/${convId}`;
  if (page.url() === 'about:blank') {
    await page.goto(path, { waitUntil: 'commit' });
    await waitForConversationReady(page, adjusted(COLD_BOOT_MS));
    return;
  }
  if (new URL(page.url()).pathname !== path) await navigateInApp(page, path);
  // The session view has a composer of its own: it must be gone before the conversation's counts.
  await expect(page.getByTestId('live-session-view')).toHaveCount(0, { timeout: adjusted(5_000) });
  await waitForConversationReady(page);
}

/** The conversation view is usable: composer mounted, feed rendered a bubble. */
export async function waitForConversationReady(page: Page, timeout?: number) {
  await page.locator('textarea[placeholder^="Reply to sender"]').waitFor({ state: 'visible', timeout });
  await page.locator('[data-testid^="message-bubble-"]').first().waitFor({ state: 'visible', timeout });
}

/**
 * Open a conversation the way a person does from the home strip: click its
 * row (``navigation.openDock`` → URL → loader). The app is already booted, so
 * this is a warm in-app navigation.
 */
export async function openConversationFromStrip(page: Page, convId: string) {
  await page.locator(`[data-testid="stream-inbox-conversation-row"][data-conversation-id="${convId}"]`).click();
  await page.waitForURL(new RegExp(`/dock/conversation/${convId}`));
  await waitForConversationReady(page);
}

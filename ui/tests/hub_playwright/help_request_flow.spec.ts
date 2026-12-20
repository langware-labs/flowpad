/**
 * A help request between two people, in both browsers: one conversation per task, the status moves only
 * when someone acts, and every screen says the next step, who did what, and what is expected of me.
 *
 * Alice asks bob (`ask-for-help` on alice's backend); each test then drives the real UIs. Set
 * HELP_FLOW_SHOTS=<dir> to keep a screenshot of every checked screen.
 */
import { expect, test, type Browser, type Page } from '@playwright/test';
import {
  ALICE,
  BOB,
  assertPreconditions,
  openInstance,
  openConversationFromStrip,
  type InstanceConfig,
} from './helpers';

const SHOTS = process.env.HELP_FLOW_SHOTS;
const shot = async (page: Page, name: string) => {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

async function api(inst: InstanceConfig, method: string, path: string, body?: unknown) {
  const r = await fetch(`${inst.backendUrl}${path}`, {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  return (await r.json()) as { status: string; data: Record<string, unknown> | null; message?: string };
}

async function until<T>(read: () => Promise<T | null | undefined | false>, what: string): Promise<T> {
  for (let i = 0; i < 40; i++) {
    const v = await read();
    if (v) return v;
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`never: ${what}`);
}

/** Alice asks bob; resolves once bob has the task and its conversation. */
async function ask(title: string): Promise<{ conv: string; task: string }> {
  const res = await api(ALICE, 'POST', '/api/v1/graph/ask-for-help', {
    title,
    text: title,
    recipients: [{ kind: 'person', email: process.env.BOB_EMAIL || 'bob@local.test' }],
    diagnose: false,
    share_context: false,
  });
  const conv = String(res.data?.conversation_id);
  const task = String(res.data?.task_id);
  await until(async () => (await api(BOB, 'GET', `/api/v1/graph/task/${task}`)).data, 'bob has the task');
  await until(
    async () => (await api(BOB, 'GET', `/api/v1/graph/conversation/${conv}`)).data,
    'bob has the conversation',
  );
  return { conv, task };
}

async function send(inst: InstanceConfig, conv: string, text: string) {
  const form = new FormData();
  form.append('message', text);
  await fetch(`${inst.backendUrl}/api/v1/graph/conversation/${conv}/add_message`, { method: 'POST', body: form });
}

const statusOf = async (inst: InstanceConfig, task: string) =>
  String((await api(inst, 'GET', `/api/v1/graph/task/${task}`)).data?.status);

/** Who did what: every change is a person's message — never a system "Status:" post. */
async function noStatusPosts(page: Page) {
  await expect(page.locator('[data-testid^="message-bubble-"]', { hasText: /^Status:/ })).toHaveCount(0);
}

test.describe.configure({ mode: 'serial' });

/** One page per person for the whole file: a cold load of the dev bundle alone takes most of a test's
 *  budget, so after the first load a test moves in the app (router URL change), as a person clicking would. */
const pages = new Map<string, Page>();
const NAMES = ['printer', 'chat', 'editor'] as const;
const requests: Record<string, { conv: string; task: string }> = {};
let shared: Browser | null = null;

async function person(inst: InstanceConfig): Promise<Page> {
  let page = pages.get(inst.name);
  if (!page) {
    page = (await openInstance(shared!, inst)).page;
    // Two loading stages, each its own step: the dev bundle's modules, then the app's first render.
    await page.goto('/dock/stream_inbox?viewMode=standard', { waitUntil: 'domcontentloaded' });
    await page.getByTestId('vibe-assign-task').waitFor();
    pages.set(inst.name, page);
  }
  return page;
}

async function open(page: Page, path: string) {
  await page.evaluate((to) => {
    window.history.pushState({}, '', to);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, path);
}

async function gotoConversation(page: Page, conv: string) {
  // As a person goes: back to the Stream Inbox, then the conversation's row.
  const back = page.getByRole('button', { name: 'Back to stream inbox' });
  if (await back.isVisible()) await back.click();
  else await open(page, '/dock/stream_inbox?viewMode=standard');
  await openConversationFromStrip(page, conv);
}

test.beforeAll(async ({ browser }) => {
  await assertPreconditions();
  shared = browser;
  await person(ALICE); // one at a time: two dev bundles booting together starve each other
  await person(BOB);
});

// One hook per request (each hook has its own budget): asking is the backend's slow step, not what is tested.
for (const name of NAMES) {
  test.beforeAll(async () => {
    requests[name] = await ask(`${name} ${Date.now()}`);
  });
}

test('Done asks the helper for a closing line; the asker reads it and both see it done', async () => {
  const { conv, task } = requests['printer'];
  const bob = await person(BOB);
  await gotoConversation(bob, conv);
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'mine');
  // A plain task's row: no help-only buttons.
  await expect(bob.getByTestId('help-fixed')).toHaveCount(0);
  await expect(bob.getByTestId('help-need-info')).toHaveCount(0);
  await shot(bob, '1-bob-your-turn');

  await bob.getByTestId('task-status-done').click();
  await expect(bob.getByTestId('task-done-prompt')).toContainText('how it ended');
  expect(await statusOf(BOB, task)).toBe('to_do');
  await shot(bob, '2-bob-done-prompt');
  await bob.getByTestId('task-done-line').first().click();
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'done');
  await noStatusPosts(bob);
  await shot(bob, '3-bob-done');

  await until(async () => (await statusOf(ALICE, task)) === 'done', 'alice sees it done');
  const alice = await person(ALICE);
  await gotoConversation(alice, conv);
  await expect(alice.locator('[data-testid^="message-bubble-"]', { hasText: 'Fixed — please check' })).toBeVisible();
  await shot(alice, '4-alice-reads-the-line');
});

test('chat alone moves nothing and lights no badge', async () => {
  const { conv, task } = requests['chat'];
  for (let i = 0; i < 4; i++) await send(i % 2 ? ALICE : BOB, conv, `just chatting ${i}`);
  expect(await statusOf(ALICE, task)).toBe('to_do');
  expect(await statusOf(BOB, task)).toBe('to_do');
  const alice = await person(ALICE);
  await gotoConversation(alice, conv);
  await expect(alice.getByTestId('help-turn-chip')).toContainText('Waiting for Bob');
  await noStatusPosts(alice);
  await shot(alice, '7-alice-chat-only');
});

test("a task's editor sends you to its conversation instead of a second comment thread", async () => {
  const { conv, task } = requests['editor'];
  const bob = await person(BOB);
  await open(bob, `/dock/assets/editor/task/typeid/task-${task}`);
  await expect(bob.getByTestId('task-discuss-in-conversation')).toBeVisible();
  await expect(bob.locator('textarea[placeholder^="Add a comment"]')).toHaveCount(0);
  await shot(bob, '8-bob-editor');
  await bob.getByTestId('task-discuss-in-conversation').getByRole('button').click();
  await bob.waitForURL(new RegExp(`/dock/conversation/${conv}`));
});

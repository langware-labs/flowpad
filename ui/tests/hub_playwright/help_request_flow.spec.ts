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

const formAtt = (formId: string, check: boolean, q = '') => ({
  attachment_type: 'type_id',
  data: `message_form-${formId}`,
  prompt_preview: JSON.stringify({
    form_id: formId,
    title: q || 'Does it work now?',
    fields: [
      check
        ? { id: 'help_result', label: 'Does it work now?', type: 'buttons', options: ['Works', 'Still happening'] }
        : { id: 'help_answer', label: q, type: 'long_text' },
    ],
  }),
});

async function send(inst: InstanceConfig, conv: string, text: string, attachment?: object) {
  const form = new FormData();
  form.append('message', text);
  if (attachment) form.append('attachment', JSON.stringify([attachment]));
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
const NAMES = ['printer', 'vpn', 'mail', 'chat', 'editor'] as const;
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

/** The asker's 🙋 row for this request (the popover lists every request waiting on her). */
async function askedRow(page: Page, task: string) {
  await page.keyboard.press('Escape');
  const button = page.getByTestId('vibe-assign-task');
  // Before its list loads the button opens "Ask for help": click once a request waits on her.
  await expect(button).not.toHaveAttribute('data-needs-me', '0');
  await button.click();
  return page.getByTestId(`vibe-help-task-${task}`);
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

test('Fixed → Works: the helper acts, the asker confirms from 🙋, both see it done', async () => {
  const { conv, task } = requests['printer'];
  const bob = await person(BOB);
  await gotoConversation(bob, conv);
  // Next step: one obvious action for the helper. What is expected: "Your turn".
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'mine');
  await expect(bob.getByTestId('help-fixed')).toContainText('ask Alice to check');
  await noStatusPosts(bob);
  await shot(bob, '1-bob-your-turn');

  await bob.getByTestId('help-fixed').click();
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'theirs');
  await expect(bob.getByTestId('help-turn-chip')).toContainText('Waiting for Alice');
  // The task stays in his bar; nothing is asked of bob now.
  await expect(bob.getByTestId('help-request-note')).toContainText('Waiting for Alice to check');
  await expect(bob.getByTestId('help-fixed')).toHaveCount(0);
  await shot(bob, '2-bob-waiting');

  // The asker: 🙋 says what is asked of her, and the answer is one click there.
  const alice = await person(ALICE);
  const row = await askedRow(alice, task);
  await expect(row.getByTestId('help-ask-check')).toContainText('asks you to check the fix');
  await shot(alice, '3-alice-popover');
  await row.getByTestId('help-answer-works').click();
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'done');
  await expect(bob.getByTestId('help-request-note')).toContainText('Alice says it works');
  await noStatusPosts(bob);
  await shot(bob, '4-bob-done');
  expect(await statusOf(BOB, task)).toBe('done');
});

test('Still happening gives the turn back to the helper', async () => {
  const { conv, task } = requests['vpn'];
  await send(BOB, conv, 'Fixed — please check', formAtt(crypto.randomUUID(), true));
  await until(async () => (await statusOf(ALICE, task)) === 'waiting_reply', 'alice sees waiting_reply');
  const alice = await person(ALICE);
  await (await askedRow(alice, task)).getByTestId('help-answer-still').click();
  await until(async () => (await statusOf(BOB, task)) === 'to_do', 'bob has it back');
  const bob = await person(BOB);
  await gotoConversation(bob, conv);
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'mine');
  await expect(bob.getByTestId('help-fixed')).toBeVisible();
  await shot(bob, '5-bob-back-to-him');
});

test('Need info: the question is what the asker sees in 🙋', async () => {
  const { conv, task } = requests['mail'];
  const bob = await person(BOB);
  await gotoConversation(bob, conv);
  await bob.getByTestId('help-need-info').click();
  await bob.getByTestId('help-need-info-input').fill('Which mailbox?');
  await bob.getByTestId('help-need-info-ask').click();
  await expect(bob.getByTestId('help-turn-chip')).toHaveAttribute('data-turn', 'theirs');
  const alice = await person(ALICE);
  await expect((await askedRow(alice, task)).getByTestId('help-ask-info')).toContainText('Which mailbox?');
  await shot(alice, '6-alice-question');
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

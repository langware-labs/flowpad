/**
 * Threads on Flowpad's own chat, between two users on two instances — the runbook is `native_threads.md`.
 *
 * A (THREADS_A_* ports) starts a conversation with B (THREADS_B_*) through the hub. B answers A's
 * message with Reply — a quote that stays in the timeline and opens no thread (35d187603). A writes
 * into the thread rooted at its message (`thread_root_id`), which opens it; A opens it, writes into it
 * from the composer; B sees the thread grow and A's message unquoted. Both sides are sender AND receiver.
 * The hub must mirror `reply_to_id` / `thread_root_id` (FlowPad 9e28d65fc).
 */
import { expect, request, test, type APIRequestContext, type Browser, type Page } from '@playwright/test';
import { graphCall, messageBubble, sendButton, skipLlmSetup } from '../_shared/conversation';
import { adjusted } from '../../adjustableTimeout';

const A = {
  ui: `http://localhost:${process.env.THREADS_A_UI || '5022'}`,
  api: `http://localhost:${process.env.THREADS_A_API || '6022'}`,
};
const B = {
  ui: `http://localhost:${process.env.THREADS_B_UI || '5023'}`,
  api: `http://localhost:${process.env.THREADS_B_API || '6023'}`,
  email: process.env.THREADS_B_EMAIL || 'thr-7@local.test',
};

let apiA: APIRequestContext;
let apiB: APIRequestContext;
let conversationId = '';
let rootId = '';
const nonce = Math.random().toString(36).slice(2, 8);

const call = graphCall;

async function page(browser: Browser, ui: string): Promise<Page> {
  const ctx = await browser.newContext({ baseURL: ui });
  await skipLlmSetup(ctx);
  return ctx.newPage();
}

const bubble = messageBubble;

async function openConversation(p: Page) {
  // From the base stream inbox: Flowpad's own chat is listed there beside every channel's.
  await p.goto('/dock/stream_inbox');
  const row = p.getByTestId('stream-inbox-conversation-row').filter({ hasText: nonce }).first();
  await expect(row, 'the conversation is not listed in the stream inbox').toBeVisible({ timeout: adjusted(20_000) });
  await row.click();
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  test.setTimeout(adjusted(90_000));
  apiA = await request.newContext({ baseURL: A.api });
  apiB = await request.newContext({ baseURL: B.api });
  const projects = await call<Array<{ id: string; uname?: string }>>(apiA, 'get', '/graph/project');
  const project = projects.find((p) => p.uname === 'local')?.id;
  const conv = await call<{ conversation_id: string }>(apiA, 'post', '/graph/conversation-create', {
    project_id: project,
    title: `threads ${nonce}`,
    members: [{ email: B.email }],
  });
  conversationId = conv.conversation_id;
  await call(apiA, 'post', `/graph/conversation/${conversationId}/share`, { recipients: [B.email] });
  const root = await call<{ flow_message_id: string }>(apiA, 'post', `/graph/conversation/${conversationId}/add_message`, {
    text: `root ${nonce}`,
  });
  rootId = root.flow_message_id;
  // B's machine has the conversation and the root.
  await expect
    .poll(
      async () => {
        await call(apiB, 'post', '/graph/conversation-list', {});
        const res = await apiB.post('/api/v1/graph/conversation-transcript', { data: { conversation_id: conversationId } });
        const json = await res.json();
        return (json.data?.messages ?? []).map((m: { id: string }) => m.id);
      },
      { timeout: adjusted(30_000), message: "B never received A's root" },
    )
    .toContain(rootId);
});

test.afterAll(async () => {
  await apiA?.dispose();
  await apiB?.dispose();
});

test("B answers A's message with Reply (a quote, no thread); a thread opens when A writes into one; both see it grow", async ({ browser }) => {
  test.setTimeout(adjusted(120_000));
  const shots = process.env.SHOT_DIR;
  const b = await page(browser, B.ui);
  const a = await page(browser, A.ui);

  // ── B: Reply on A's root (receiver of the root, sender of the reply) ──
  await openConversation(b);
  await expect(bubble(b, `root ${nonce}`)).toBeVisible();
  // Reply is the bubble's own hover action (not in its ⋮ menu).
  await bubble(b, `root ${nonce}`).hover();
  await bubble(b, `root ${nonce}`).getByTestId('message-reply').click();
  await expect(b.getByTestId('composer-reply-banner')).toContainText(`root ${nonce}`);
  await b.getByRole('textbox').last().fill(`which home ${nonce}?`);
  await sendButton(b).click();
  // A reply only quotes: it stays in the timeline beside the root, and no thread opens.
  await expect(bubble(b, `which home ${nonce}?`).getByTestId('message-quote')).toContainText(`root ${nonce}`, {
    timeout: adjusted(20_000),
  });
  await expect(bubble(b, `root ${nonce}`)).toBeVisible();
  await expect(b.getByTestId('thread-stack-open')).toHaveCount(0);
  if (shots) await b.screenshot({ path: `${shots}/native-1-b-replied.png`, fullPage: true });

  // ── A: the quoted reply arrives in the timeline; then A writes INTO the thread rooted at the root ──
  await openConversation(a);
  await expect(bubble(a, `which home ${nonce}?`).getByTestId('message-quote')).toContainText(`root ${nonce}`, {
    timeout: adjusted(30_000),
  });
  await expect(a.getByTestId('thread-stack-open')).toHaveCount(0);
  // Writing into a thread is what opens one (`send(in_thread=<message>)` on the wire: `thread_root_id`).
  await call(apiA, 'post', `/graph/conversation/${conversationId}/add_message`, {
    text: `43 or 51 ${nonce}`,
    thread_root_id: rootId,
  });
  await expect(a.getByTestId('thread-stack-open')).toContainText('1 earlier in this thread', { timeout: adjusted(20_000) });
  await a.getByTestId('thread-stack-open').click();
  await expect(a).toHaveURL(/[?&]thread=/);
  await expect(a.getByTestId('thread-header-title')).toContainText(`root ${nonce}`);
  await expect(a.getByTestId('thread-header-count')).toContainText('2 messages');
  if (shots) await a.screenshot({ path: `${shots}/native-2-a-thread.png`, fullPage: true });

  // ── A: write into the open thread from the composer (no quote) ──
  await expect(a.getByTestId('composer-thread-banner')).toContainText(`root ${nonce}`);
  await a.getByRole('textbox').last().fill(`43 ${nonce}`);
  await sendButton(a).click();
  await expect(a.getByTestId('thread-header-count')).toContainText('3 messages', { timeout: adjusted(20_000) });
  await expect(bubble(a, `43 ${nonce}`).getByTestId('message-quote')).toHaveCount(0);

  // ── B: the thread arrived and grew to three; A's message is in it, unquoted ──
  await expect(b.getByTestId('thread-stack-open')).toContainText('2 earlier in this thread', { timeout: adjusted(30_000) });
  await b.getByTestId('thread-stack-open').click();
  await expect(b.getByTestId('thread-header-count')).toContainText('3 messages');
  await expect(bubble(b, `43 ${nonce}`)).toBeVisible();
  await expect(bubble(b, `43 ${nonce}`).getByTestId('message-quote')).toHaveCount(0);
  if (shots) await b.screenshot({ path: `${shots}/native-3-b-thread.png`, fullPage: true });

  // Back to every message on both.
  for (const p of [a, b]) {
    await p.getByTestId('thread-header-all').click();
    await expect(p).not.toHaveURL(/[?&]thread=/);
    await expect(p.getByTestId('thread-stack-open')).toContainText('2 earlier in this thread');
  }
});

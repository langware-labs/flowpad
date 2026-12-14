/** The approved mock `tag-markread`, walked in a real browser (tag_mark_read.md):
 * tag menu → + on the tag → IF tag THEN Mark as read → Save → Run on existing → confirmed → read.
 * Messages come from the Telegram loopback double; nothing else is doubled (no condition → no Decision API).
 * Run on a disposable instance, never prod.
 */
import { spawn, type ChildProcess } from 'node:child_process';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { apiContext, apiOrigin, configuredFileEnv, REPO_ROOT } from '../_shared/api';
import { dismissSetupModal } from '../triggers/helpers';

const run = Date.now();
const tag = `qa.markread-${run}.newsletter`;
const shots = process.env.AUTOMATIONS_SHOTS;
let api: APIRequestContext;
let doubles: ChildProcess;
let control = '';
let sourceId = '';
let triggerId = '';
/** Three tagged (two unread, one read) and one untagged. */
const messages: Record<'first' | 'second' | 'read' | 'other', { id: string; conversation: string; text: string }> = {
  first: { id: '', conversation: '', text: `Weekly digest ${run}` },
  second: { id: '', conversation: '', text: `Product news ${run}` },
  read: { id: '', conversation: '', text: `Old digest ${run}` },
  other: { id: '', conversation: '', text: `Invoice ${run}` },
};

type Message = { id: string; text: string; conversation_id: string; tags: string[]; is_read: boolean };

async function graph<T = Record<string, unknown>>(method: 'get' | 'post' | 'delete', route: string, data?: unknown): Promise<T> {
  const response = await api[method](`/api/v1/graph/${route}`, data === undefined ? undefined : { data });
  const result = await response.json();
  expect(response.ok() && result.status === 'SUCCESS', `${method} ${route}: ${JSON.stringify(result)}`).toBe(true);
  return result.data as T;
}
const read = async (key: keyof typeof messages) => (await graph<Message>('get', `flow_message/${messages[key].id}`)).is_read;
async function shot(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, animations: 'disabled' });
}

test.describe.configure({ mode: 'serial' });
test.beforeAll(async () => {
  expect(process.env.FLOW_INSTANCE, 'set a disposable FLOW_INSTANCE').toBeTruthy();
  expect(process.env.FLOW_INSTANCE).not.toBe('prod');
  api = await apiContext();
  await graph('post', 'tag', { name: tag, title: 'newsletter', description: 'Newsletters', stream_inbox: true, color: '#f87171' });
  doubles = spawn('uv', ['run', 'python', 'tests/e2e/channel_doubles.py', '--backend', apiOrigin(), '--channels', 'telegram'], {
    cwd: REPO_ROOT, env: { ...process.env, ...configuredFileEnv(), FLOWPAD_SKIP_DOTENV: 'true' }, stdio: ['ignore', 'pipe', 'pipe'],
  });
  control = await new Promise<string>((resolve, reject) => {
    let buffer = '', errors = '';
    doubles.stderr!.on('data', (chunk) => { errors += String(chunk); });
    doubles.stdout!.on('data', (chunk) => {
      buffer += String(chunk);
      const line = buffer.split('\n').find((value) => value.includes('"control"'));
      if (line) resolve(JSON.parse(line).control);
    });
    doubles.on('exit', (code) => reject(new Error(`channel fixture exited ${code}: ${errors}`)));
  });
  const entry = (await (await api.get(`${control}/channels`)).json()).telegram;
  const source = await graph<{ id: string }>('post', 'data_source', { name: `Mark read e2e ${run}`, provider: 'telegram',
    config: entry.config, inbound_allowed_senders: [], ...entry.fields, ...(entry.secret_store ? { secret_store: entry.secret_store } : {}) });
  sourceId = source.id;
  await graph('post', `data_source/${sourceId}/verify`, {});
  for (const [index, value] of Object.values(messages).entries()) {
    expect((await api.post(`${control}/deliver`, { data: { channel: 'telegram', text: value.text, sender: `${run}${index}` } })).ok()).toBe(true);
  }
  await graph('post', `data_source/${sourceId}/sync`, {});
  await expect.poll(async () => {
    const rows = await graph<Message[]>('get', 'flow_message');
    for (const value of Object.values(messages)) {
      const found = rows.find((row) => row.text === value.text);
      if (found) Object.assign(value, { id: found.id, conversation: found.conversation_id });
    }
    return Object.values(messages).every((value) => value.id);
  }, { timeout: 30_000 }).toBe(true);
  // A stranger's message is held until the person lets it run (d4e5d6a0e): the rule never sees a held one.
  for (const value of Object.values(messages)) await graph('post', `flow_message/${value.id}/run-once`, {});
  for (const key of ['first', 'second', 'read'] as const) await graph('post', `flow_message/${messages[key].id}/tags/${encodeURIComponent(tag)}`);
  await graph('post', `flow_message/${messages.read.id}/stream-inbox-update`, { is_read: true });
  expect(await read('first')).toBe(false);
  expect(await read('read')).toBe(true);
});
test.beforeEach(async ({ page }) => { await dismissSetupModal(page); });
test.afterAll(async () => {
  if (triggerId) await graph('delete', `trigger/${triggerId}`).catch(() => undefined);
  if (control) await api.post(`${control}/shutdown`);
  if (doubles && doubles.exitCode === null) doubles.kill('SIGTERM');
  await api?.dispose();
});

test('1 · the tag menu groups automations by tag; its + starts a rule on that tag', async ({ page }) => {
  // The already-read one: opening a conversation reads it, and the other two must stay unread for step 5.
  await page.goto(`/dock/conversation/${messages.read.conversation}`);
  const bubble = page.getByTestId(`message-bubble-${messages.read.id}`);
  await expect(bubble).toBeVisible();
  await bubble.getByTestId('message-tags').getByTestId('message-tags-menu').click();
  await page.getByTestId('message-tags-tab-automations').click();
  await expect(page.getByTestId(`automation-tag-group-${tag}`)).toHaveText('newsletter');
  await expect(page.getByTestId('conversation-automation-new')).toHaveCount(0);
  await shot(page, '1-autos');
  await page.getByTestId(`automation-tag-add-${tag}`).click();
  await expect(page).toHaveURL(/\/dock\/automations\?.*creating=message/);
  expect(new URL(page.url()).searchParams.get('tag')).toBe(tag);
});

test('2–4 · IF tag THEN Mark as read: nothing else on the page until asked; Save', async ({ page }) => {
  await page.goto(`/dock/automations?creating=message&tag=${encodeURIComponent(tag)}`);
  await expect(page.getByTestId('message-rule-tags')).toContainText(tag);
  await expect(page.getByTestId('rule-step-0')).toHaveCount(0);
  for (const id of ['message-rule-catch-text', 'message-rule-fast-test', 'message-rule-try', 'message-rule-report-to'])
    await expect(page.getByTestId(id)).toHaveCount(0);
  await shot(page, '2-rule');
  // + Condition shows the sentence and its tests; a fresh page hides them again.
  await page.getByTestId('message-rule-add-condition').click();
  await expect(page.getByTestId('message-rule-catch-text')).toBeVisible();
  await expect(page.getByTestId('message-rule-try')).toBeVisible();
  await page.reload();
  await expect(page.getByTestId('message-rule-catch-text')).toHaveCount(0);
  await page.getByTestId('rule-step-add').click();
  await shot(page, '3-menu');
  await page.getByTestId('rule-step-kind-mark_read').click();
  await expect(page.getByTestId('rule-step-0')).toHaveAttribute('data-kind', 'mark_read');
  await expect(page.getByTestId('rule-step-up-0')).toHaveCount(0);
  await expect(page.getByTestId('message-rule-report-to')).toHaveCount(0);
  await shot(page, '4-mr');
  await page.getByTestId('automation-save').click();
  await expect(page).toHaveURL(/trigger=/);
  triggerId = new URL(page.url()).searchParams.get('trigger')!;
});

test('5–7 · Run on existing: counts the unread tagged, Cancel runs nothing, Run marks them read', async ({ page }) => {
  await page.goto(`/dock/automations?trigger=${triggerId}`);
  const button = page.getByTestId('message-rule-run-existing');
  await expect(button).toHaveText(/Run on existing · 2/);
  await shot(page, '5-saved');
  await button.click();
  const dialog = page.getByTestId('message-rule-run-existing-dialog');
  await expect(dialog).toContainText('Run on 2 messages?');
  await expect(dialog).toContainText('that is still unread is marked as read');
  await shot(page, '6-confirm');
  await page.getByTestId('message-rule-run-existing-dialog-cancel').click();
  await expect(dialog).toHaveCount(0);
  expect(await read('first')).toBe(false);
  await button.click();
  await page.getByTestId('message-rule-run-existing-dialog-confirm').click();
  await expect(page.getByTestId('message-rule-run-existing-done')).toContainText('2 marked as read');
  await expect(dialog).toHaveCount(0);
  await shot(page, '7-done');
  await expect.poll(async () => [await read('first'), await read('second')], { timeout: 30_000 }).toEqual([true, true]);
  expect(await read('other')).toBe(false);
  await page.reload();
  await expect(page.getByTestId('message-rule-run-existing')).toHaveCount(0);   // nothing left to run on
});

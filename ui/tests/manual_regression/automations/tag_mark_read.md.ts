/** The approved mock `tag-markread`, walked in a real browser (tag_mark_read.md):
 * tag menu → Create new automation → IF tag THEN Mark as read → Save → Run on existing → confirmed → read.
 * Messages come from the Telegram loopback double; nothing else is doubled (no condition → no Decision API).
 * Run on a disposable instance, never prod.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { apiContext } from '../_shared/api';
import { dismissSetupModal } from '../triggers/helpers';
import { graphOf, telegramDouble, type Graph } from './telegram-double';

const run = Date.now();
const tag = `qa.markread-${run}.newsletter`;
const shots = process.env.AUTOMATIONS_SHOTS;
let api: APIRequestContext;
let graph: Graph;
let telegram: Awaited<ReturnType<typeof telegramDouble>>;
let triggerId = '';
/** Three tagged (two unread, one read) and one untagged. */
const messages: Record<'first' | 'second' | 'read' | 'other', { id: string; conversation: string; text: string }> = {
  first: { id: '', conversation: '', text: `Weekly digest ${run}` },
  second: { id: '', conversation: '', text: `Product news ${run}` },
  read: { id: '', conversation: '', text: `Old digest ${run}` },
  other: { id: '', conversation: '', text: `Invoice ${run}` },
};

const read = async (key: keyof typeof messages) => (await graph<{ is_read: boolean }>('get', `flow_message/${messages[key].id}`)).is_read;
async function shot(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, animations: 'disabled' });
}

test.describe.configure({ mode: 'serial' });
test.beforeAll(async () => {
  expect(process.env.FLOW_INSTANCE, 'set a disposable FLOW_INSTANCE').toBeTruthy();
  expect(process.env.FLOW_INSTANCE).not.toBe('prod');
  api = await apiContext();
  graph = graphOf(api);
  await graph('post', 'tag', { name: tag, title: 'newsletter', description: 'Newsletters', stream_inbox: true, color: '#f87171' });
  telegram = await telegramDouble(api, `Mark read e2e ${run}`);
  const values = Object.values(messages);
  for (const [index, found] of (await telegram.deliver(values.map(({ text }, index) => ({ sender: `${run}${index}`, text })))).entries())
    Object.assign(values[index], { id: found.id, conversation: found.conversation_id });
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
  await telegram?.stop();
  await api?.dispose();
});

/** The tag menu of the already-read message: opening a conversation reads it, and the other two must stay unread. */
async function tagMenu(page: Page) {
  await page.goto(`/dock/conversation/${messages.read.conversation}`);
  const bubble = page.getByTestId(`message-bubble-${messages.read.id}`);
  await expect(bubble).toBeVisible();
  await bubble.getByTestId('message-tags').getByTestId('message-tags-menu').click();
}

test('1 · the tag menu starts a rule on its tag', async ({ page }) => {
  await tagMenu(page);
  await expect(page.getByTestId('message-tags-automations')).toHaveCount(0);
  await shot(page, '1-menu');
  await page.getByTestId('message-tags-create-automation').click();
  await expect(page).toHaveURL(/\/dock\/automations\?.*creating=message/);
  expect(new URL(page.url()).searchParams.get('tag')).toBe(tag);
});

test('2–4 · IF tag THEN Mark as read: nothing else on the page until asked; Save', async ({ page }) => {
  await page.goto(`/dock/automations?creating=message&tag=${encodeURIComponent(tag)}`);
  await expect(page.getByTestId('message-rule-tags').locator(`[data-tag="${tag}"]`)).toBeVisible();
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
  // The tag menu lists it under its tag, whose + starts another on that tag.
  await tagMenu(page);
  await expect(page.getByTestId('message-tags-automations')).toHaveText('Automations');
  await expect(page.getByTestId(`automation-tag-group-${tag}`)).toHaveText('newsletter');
  await page.getByTestId(`automation-tag-add-${tag}`).click();
  await expect(page).toHaveURL(/creating=message/);
  expect(new URL(page.url()).searchParams.get('tag')).toBe(tag);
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

/** The approved tag-classifier mock, walked in a real browser on a disposable instance.
 * Backend: tests/e2e/mock_worker_backend.py with MOCK_DECISION=1 MOCK_DECISION_MATCH=1 — only the
 * Decision API is doubled (it picks the option whose meaning the message mentions most); HTTP, DB, bus
 * and the telegram arrival path are real. Run it with `bash scripts/test_message_tags_browser.sh tag_classifier`.
 *
 * Scenarios: the row cell (no tags / one / many), the quick menu (see, remove, tick, ▶ classify), Edit tags… → the
 * editor with the message carried, add a sub-tag, Run, edit instructions → Rerun, Another message → Run, Apply,
 * and Classify on ticked rows: the notice, then the proposal reviewed and applied inside the automation's message.
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { apiContext } from '../_shared/api';
import { dismissSetupModal } from '../triggers/helpers';
import { graphOf, telegramDouble, type Arrived, type Graph } from './telegram-double';

const stamp = Date.now();
const TREE: Array<[string, string, string]> = [
  ['stream_inbox.support', '#3b82f6', 'Getting help with the product'],
  ['stream_inbox.support.billing', '#8b5cf6', 'Invoices, payment methods, plan changes'],
  ['stream_inbox.support.refund', '#f97316', 'Asks for money back'],
  ['stream_inbox.sales', '#22c55e', 'Buying, pricing, partnerships'],
  ['stream_inbox.sales.intro', '#14b8a6', 'An introduction call with someone new'],
  ['stream_inbox.urgent', '#e11d48', 'Needs an answer today'],
];
const TEXT = {
  many: `I was charged twice and I want my money back ${stamp}`,
  one: `Can we book an introduction call next week ${stamp}`,
  none: `Hello there ${stamp}`,
};
let api: APIRequestContext;
let graph: Graph;
let telegram: Awaited<ReturnType<typeof telegramDouble>>;
const arrived: Record<string, Arrived> = {};

const tagsOf = async (key: keyof typeof TEXT) => (await graph<Arrived>('get', `flow_message/${arrived[key].id}`)).tags;
const row = (page: Page, key: keyof typeof TEXT) =>
  page.locator(`[data-testid="stream-inbox-conversation-row"][data-conversation-id="${arrived[key].conversation_id}"]`);
const cell = (page: Page, key: keyof typeof TEXT) => row(page, key).getByTestId('message-tags-menu');
/** The whole tag of a row: its name and what comes after the pencil. */
const pill = (page: Page, key: keyof typeof TEXT) => row(page, key).locator('.tag-pill');
/** Add a tag from the open menu. */
async function add(page: Page, name: string) {
  await picker(page).getByTestId('tag-add').click();
  await page.getByTestId('quick-tag-field').fill(name);
  await page.getByTestId(`quick-tag-tag-${name}`).click();
}
const picker = (page: Page) => page.getByTestId('message-tags-picker');

test.describe.configure({ mode: 'serial' });
test.use({ launchOptions: { args: ['--enable-unsafe-swiftshader'] } });

test.beforeAll(async () => {
  expect(process.env.FLOW_INSTANCE, 'set a disposable FLOW_INSTANCE').toMatch(/^tags-rig-/);
  api = await apiContext();
  graph = graphOf(api);
  // Arrivals are tagged here by hand, so the row states are exactly the mock's.
  await graph('post', 'flow_message/classification-settings', { enabled: false, include_flow_tags: false, root: 'stream_inbox' });
  for (const [name, color, description] of TREE) await graph('post', 'tag', { name, color, description, stream_inbox: true });
  telegram = await telegramDouble(api, `Tag classifier ${stamp}`);
  const keys = Object.keys(TEXT) as Array<keyof typeof TEXT>;
  const messages = await telegram.deliver(keys.map((key) => ({ sender: `${key}-${stamp}`, text: TEXT[key] })));
  for (const [index, message] of messages.entries()) arrived[keys[index]] = message;
  await graph('post', `flow_message/${arrived.many.id}/set-tags`, { tags: ['stream_inbox.support.billing', 'stream_inbox.urgent', 'stream_inbox.sales'] });
  await graph('post', `flow_message/${arrived.one.id}/set-tags`, { tags: ['stream_inbox.support.billing'] });
});

test.beforeEach(async ({ page }) => {
  await dismissSetupModal(page);
});
test.afterAll(async () => {
  await telegram?.stop();
  await api?.dispose();
});

test('row cell: crossed tag when none, the chip when one, first + count when more', async ({ page }) => {
  await page.goto('/dock/stream_inbox');
  await expect(cell(page, 'none')).toHaveAttribute('aria-label', 'No tags — add one');
  await expect(cell(page, 'none')).toHaveText('');
  await expect(cell(page, 'one')).toHaveText('billing');
  await expect(pill(page, 'many')).toHaveText('billing+2');
  await expect(pill(page, 'one')).toHaveAttribute('style', /#8b5cf6|139, 92, 246/);
  expect((await row(page, 'many').boundingBox())!.height).toBe(36);
});

test('quick menu on many tags: see them, remove one with ✕, add it back', async ({ page }) => {
  await page.goto('/dock/stream_inbox');
  await cell(page, 'many').click();
  await expect(picker(page)).toBeVisible();
  const box = await picker(page).boundingBox();
  expect(box!.x, 'the menu opens beside its row, not at the window corner').toBeGreaterThan(200);
  const selected = picker(page).getByTestId('message-picker-tags');
  await expect(selected.locator('[data-message-tag]')).toHaveCount(3);
  await selected.getByRole('button', { name: 'Remove tag stream_inbox.urgent', exact: true }).click();
  await expect.poll(() => tagsOf('many')).not.toContain('stream_inbox.urgent');
  await add(page, 'stream_inbox.urgent');
  await expect.poll(() => tagsOf('many')).toContain('stream_inbox.urgent');
  await expect(selected.locator('[data-message-tag]')).toHaveCount(3);
  await picker(page).getByTestId('message-tags-advanced').click();
  // Reload keeps the menu open, Advanced too: it lives in the URL.
  await page.reload();
  await expect(picker(page)).toBeVisible();
  await picker(page).getByTestId('message-tags-close').click();
  await expect(picker(page)).toHaveCount(0);
});

test('quick menu on no tags: says so, + tags the message, ✕ clears it', async ({ page }) => {
  await page.goto('/dock/stream_inbox');
  await cell(page, 'none').click();
  await expect(picker(page)).toContainText('No tags yet');
  await add(page, 'stream_inbox.sales.intro');
  await expect.poll(() => tagsOf('none')).toEqual(['stream_inbox.sales.intro']);
  await expect(cell(page, 'none')).toHaveText('intro');
  await picker(page).getByRole('button', { name: 'Remove tag stream_inbox.sales.intro' }).click();
  await expect.poll(() => tagsOf('none')).toEqual([]);
  await expect(cell(page, 'none')).toHaveAttribute('aria-label', 'No tags — add one');
});

test('quick menu on no tags: ▶ classifies the message and tags it, a tag taken off by hand too', async ({ page }) => {
  const intro = 'stream_inbox.sales.intro';
  await graph('post', `flow_message/${arrived.one.id}/set-tags`, { tags: [intro] });
  await graph('post', `flow_message/${arrived.one.id}/set-tags`, { tags: [] });
  await page.goto('/dock/stream_inbox');
  await cell(page, 'one').click();
  await expect(picker(page)).toContainText('No tags yet');
  await picker(page).getByTestId('message-tags-run').click();
  await expect(picker(page).getByTestId('message-picker-tags').locator(`[data-message-tag="${intro}"]`)).toBeVisible();
  await expect(cell(page, 'one')).toHaveText('intro');
  expect(await tagsOf('one')).toEqual([intro]);
  await graph('post', `flow_message/${arrived.one.id}/set-tags`, { tags: ['stream_inbox.support.billing'] });
});

test('Edit tags… opens the editor on this message; add a sub-tag; Run lands on the tree', async ({ page }) => {
  await page.goto('/dock/stream_inbox');
  await cell(page, 'many').click();
  await picker(page).getByTestId('message-tags-advanced').click();
  await picker(page).getByTestId('message-tags-manage').click();
  await expect(page.getByTestId('stream-inbox-tags-page')).toBeVisible();
  await expect(page.getByTestId('stream-inbox-tag-try-message')).toContainText(`many-${stamp}`);

  await page.getByTestId('stream-inbox-tag-add-stream_inbox.support').click();
  await page.getByTestId('stream-inbox-tag-child-name').fill('Chargeback');
  await expect(page.getByText('stream_inbox.support.chargeback')).toBeVisible();
  await page.getByTestId('stream-inbox-tag-child-save').click();
  await expect(page.getByTestId('stream-inbox-tag-row-stream_inbox.support.chargeback')).toBeVisible();
  await expect(page).toHaveURL(/node=stream_inbox\.support\.chargeback/);

  await page.getByTestId('stream-inbox-tag-try-run').click();
  await expect(page.getByTestId('stream-inbox-tag-try-landed').getByTitle('stream_inbox.support.refund')).toBeVisible();
  await expect(page.getByTestId('stream-inbox-tag-lands'), 'the answer is in the Try pane, not on the tree').toHaveCount(0);
  await expect(page.getByTestId('stream-inbox-tag-try-current')).toContainText('billing');
  expect(await tagsOf('many'), 'Run is a dry run').not.toContain('stream_inbox.support.refund');
});

test('edit instructions marks the result stale; Rerun moves it and shows where it was', async ({ page }) => {
  await page.goto(`/dock/tag/graph?manage=stream_inbox&message=${arrived.many.id}&conversation=${arrived.many.conversation_id}`);
  await page.getByTestId('stream-inbox-tag-try-run').click();
  await expect(page.getByTestId('stream-inbox-tag-try-landed').getByTitle('stream_inbox.support.refund')).toBeVisible();
  await page.getByTestId('stream-inbox-tag-row-stream_inbox.support.billing').click();
  await page.getByTestId('stream-inbox-tag-editor').getByRole('option', { name: 'Red', exact: true }).click();
  await page.getByTestId('stream-inbox-tag-description').fill('Charged twice: they want the money back');
  await expect(page.getByTestId('stream-inbox-tag-unsaved')).toBeVisible();
  await expect(page.getByTestId('stream-inbox-tag-try-result')).toContainText('stale');
  await page.getByTestId('stream-inbox-tag-save').click();
  await expect(page.getByTestId('stream-inbox-tag-unsaved')).toHaveCount(0);
  await page.getByTestId('stream-inbox-tag-try-run').click();
  await expect(page.getByTestId('stream-inbox-tag-try-landed').getByTitle('stream_inbox.support.billing')).toBeVisible();
  await expect(page.getByTestId('stream-inbox-tag-try-was')).toHaveText('was stream_inbox.support.refund');
  const saved = (await graph<Array<{ name: string; color: string }>>('get', 'tag')).find((tag) => tag.name === 'stream_inbox.support.billing');
  expect(saved?.color).toBe('#ef4444');
});

test('Another message → pick → Run; Apply tags the message', async ({ page }) => {
  await page.goto(`/dock/tag/graph?manage=stream_inbox&message=${arrived.many.id}&conversation=${arrived.many.conversation_id}`);
  await page.getByTestId('stream-inbox-tag-try-another').click();
  await page.getByTestId(`stream-inbox-tag-try-pick-${arrived.one.id}`).click();
  await expect(page.getByTestId('stream-inbox-tag-try-message')).toContainText(`one-${stamp}`);
  await page.getByTestId('stream-inbox-tag-try-run').click();
  await expect(page.getByTestId('stream-inbox-tag-try-landed').getByTitle('stream_inbox.sales.intro')).toBeVisible();
  await page.getByTestId('stream-inbox-tag-try-apply').click();
  await expect.poll(() => tagsOf('one')).toContain('stream_inbox.sales.intro');
});

test('ticked Stream Inbox rows → Classify: the run hands its proposal in as a message; the app reviews, keeps and applies it', async ({ page }) => {
  // The run is the real block on a scripted worker (tests/utils/classifier_run_behavior.py): the conversation
  // whose id sorts first gets a NEW tag, the other an existing one. Nothing below is stubbed.
  for (const key of ['one', 'many'] as const) await graph('post', `flow_message/${arrived[key].id}/set-tags`, { tags: [] });
  const [fresh, known] = (['one', 'many'] as const)
    .slice()
    .sort((a, b) => (arrived[a].conversation_id < arrived[b].conversation_id ? -1 : 1));
  const demo = 'stream_inbox.sales.demo';

  await page.goto('/dock/stream_inbox');
  for (const key of ['one', 'many'] as const) await row(page, key).getByTestId('stream-inbox-row-select').click();
  await page.getByTestId('stream-inbox-selection-classify').click();
  await expect(page.getByTestId('classify-notice')).toContainText('message will be sent once it is done');
  await expect(page.getByTestId('classify-dialog'), 'the window closes once the proposal is handed in').toHaveCount(0);
  expect([await tagsOf('one'), await tagsOf('many')], 'a proposal tags nothing').toEqual([[], []]);

  const message = page.locator('[data-testid="stream-inbox-conversation-row"]').filter({ has: page.getByTestId('stream-inbox-row-app-header') }).first();
  await expect(message.getByTestId('app-status-chip')).toHaveText('Needs review');
  await message.click();
  // The newest proposal: every Classify hands one more message into the same automation conversation.
  const block = page.locator('[data-testid="nano-app-frame"]').last().contentFrame();
  await block.getByTestId(`classify-tree-row-${demo}`).getByTestId('classify-tag-reject').click();
  await expect(block.getByTestId(`classify-row-${arrived[fresh].conversation_id}`).getByTestId('classify-row-new'), 'its row falls back to the tag above').toContainText('sales');

  // What was rejected is kept on the message: a reload shows it, and so does the app's page.
  await page.reload();
  await block.getByTestId('classify-tab-tags').click();
  await expect(block.getByTestId('classify-tag-undo'), 'the rejection survives a reload').toBeVisible();
  await block.getByTestId('classify-tab-convs').click();
  await block.getByTestId('classify-open-page').click();
  // The page is handed the message's state key and nothing else: no value is named in its address.
  const full = page.frameLocator('iframe[src*="app.html"]:not([data-testid="nano-app-frame"])');
  await full.getByTestId('classify-tab-tags').click();
  await expect(full.getByTestId('classify-tag-undo'), 'the page shows the same review').toBeVisible();
  await full.getByTestId('classify-tab-convs').click();
  await full.getByTestId(`classify-row-${arrived[known].conversation_id}`).getByTestId('classify-row-why').click();
  await expect(full.getByTestId('classify-row-trace')).toContainText('Scripted reading.');
  await full.getByTestId('classify-apply-all').click();
  await expect.poll(() => tagsOf(fresh)).toEqual(['stream_inbox.sales']);
  await expect.poll(() => tagsOf(known)).toEqual(['stream_inbox.sales.intro']);
  await expect(full.getByTestId('classify-summary')).toContainText('2 applied');
  const tree = await graph<Array<{ name: string }>>('get', 'tag');
  expect(tree.map((tag) => tag.name), 'a rejected tag change is never written').not.toContain(demo);
  for (const key of ['one', 'many'] as const) {
    const applied = await graph<{ message_processing: { queue: Array<{ tag: string }> } }>('get', `flow_message/${arrived[key].id}`);
    expect(applied.message_processing.queue.filter((entry) => entry.tag), 'applying starts no automation').toEqual([]);
  }
  await page.goto('/dock/stream_inbox');
  await expect(message.getByTestId('app-status-chip'), 'nothing in the review waits any more').toHaveText('Done');
});

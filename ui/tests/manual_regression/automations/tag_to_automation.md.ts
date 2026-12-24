/** The approved mock, walked in a real browser (tag_to_automation.md): an automation made
 * from a message's tag by hand, with the wand and with the helper; a failed one explained; a message with no tag.
 * Run it with `MESSAGE_TAGS_SPECS=tag_to_automation bash scripts/test_message_tags_browser.sh`.
 */
import { existsSync, readFileSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { apiContext } from '../_shared/api';
import { dismissSetupModal } from '../triggers/helpers';
import { graphOf, telegramDouble, type Arrived, type Graph } from './telegram-double';

type Rule = { id: string; name: string; enabled: boolean; message_tags?: string[]; then: { run_script?: string; steps?: Array<{ ref: string }> } };
const stamp = Date.now();
const INTRO = 'stream_inbox.sales.intro';
const REFUND = 'stream_inbox.support.refund';
const URGENT = 'stream_inbox.urgent';
const ASK = 'Draft a reply with two free times next week, then archive it.';
let api: APIRequestContext;
let graph: Graph;
let telegram: Awaited<ReturnType<typeof telegramDouble>>;
let tom: Arrived, dana: Arrived, noa: Arrived;
let failing: Rule;

const row = (page: Page, message: Arrived) =>
  page.locator(`[data-testid="stream-inbox-conversation-row"][data-conversation-id="${message.conversation_id}"]`);
const helper = (page: Page) => page.getByTestId('automation-agent');
/** The automations on Tom's tag: none before each test that makes one. */
const made = async () => (await graph<Rule[]>('get', 'trigger')).filter((rule) => rule.message_tags?.includes(INTRO));
/** The Stream Inbox, with the menu of this message's tag open. */
async function menu(page: Page, message: Arrived) {
  await page.goto('/dock/stream_inbox');
  await row(page, message).getByTestId('message-tags-menu').click();
  const open = page.getByTestId('message-tags-picker');
  await expect(open).toBeVisible();
  return open;
}
/** The menu fits under its row in this window, but not once a part of it opens. */
const SHORT = { width: 1440, height: 600 };
async function menuFits(open: Locator, last: string) {
  await expect.poll(() => open.evaluate((el) => el.scrollHeight - el.clientHeight), 'the menu itself does not scroll').toBe(0);
  await expect(open.getByTestId(last)).toBeInViewport({ ratio: 1 });
}

test.describe.configure({ mode: 'serial' });
test.beforeAll(async () => {
  expect(process.env.FLOW_INSTANCE, 'set a disposable FLOW_INSTANCE').toMatch(/^tags-rig-/);
  api = await apiContext();
  graph = graphOf(api);
  const classifier = (enabled: boolean) =>
    graph('post', 'flow_message/classification-settings', { enabled, include_flow_tags: false, root: 'stream_inbox' });
  await classifier(false); // these three are tagged by hand
  for (const [name, description] of [[INTRO, 'An introduction call'], [REFUND, 'Asks for money back'], [URGENT, 'Needs an answer today']])
    await graph('post', 'tag', { name, description, stream_inbox: true });
  const rule = (name: string, tag: string, script: string) =>
    graph<Rule>('post', 'trigger', { name: `${name} ${stamp}`, trigger_type: 'tag', tag_pattern: 'stream_inbox.*.message.projected',
      enabled: true, message_tags: [tag], then: { run_script: script } });
  failing = await rule('Draft a reply', REFUND, "echo 'No template for this topic' >&2; exit 1");
  await rule('Refund helper', REFUND, 'true');
  await rule('Flag for today', URGENT, 'true');
  telegram = await telegramDouble(api, `Tag automation ${stamp}`);
  [tom, dana, noa] = await telegram.deliver([
    { sender: `Tom ${stamp}`, text: `Can we book an introduction call ${stamp}` },
    { sender: `Dana ${stamp}`, text: `I was charged twice ${stamp}` },
    { sender: `Noa ${stamp}`, text: `Lovely app ${stamp}` },
  ]);
  // A stranger's message is held until the person lets it run: the automations never see a held one.
  for (const message of [tom, dana, noa]) await graph('post', `flow_message/${message.id}/run-once`, {});
  await graph('post', `flow_message/${tom.id}/set-tags`, { tags: [INTRO] });
  for (const tag of [REFUND, URGENT]) await graph('post', `flow_message/${dana.id}/tags/${tag}`);
  await classifier(true); // an automation on a tag needs it: the agent makes none that would never run
});
test.beforeEach(async ({ page }) => {
  await dismissSetupModal(page);
  for (const rule of await made()) await graph('delete', `trigger/${rule.id}`);
});
test.afterAll(async () => {
  await telegram?.stop();
  await api?.dispose();
});

test('1 · by hand: the tag, Create new automation, Archive, Save, and back in the Stream Inbox', async ({ page }) => {
  const full = page.viewportSize()!;
  await page.setViewportSize(SHORT);
  let open = await menu(page, tom);
  await expect(open.getByTestId('message-tags-automations')).toHaveCount(0);
  await expect(open.getByTestId('message-tags-tree')).toHaveCount(0);
  await open.getByTestId('message-tags-advanced').click();
  await expect(open.getByTestId('message-tags-tree')).toBeVisible();
  await expect(open.getByTestId('message-tags-manage')).toBeVisible();
  await menuFits(open, 'message-tags-close');
  await open.getByTestId('message-tags-close').click();
  await expect(open).toHaveCount(0);
  await page.setViewportSize(full);
  open = await menu(page, tom);
  await expect(open.getByTestId('message-tags-tree'), 'Advanced starts closed every time').toHaveCount(0);

  await open.getByTestId('message-tags-create-automation').click();
  await expect(page.getByTestId('message-rule-tags')).toContainText(INTRO);
  await expect(helper(page).getByRole('textbox')).toBeVisible();
  await expect(helper(page).getByTestId('docked-stream'), 'one line until it is asked').toHaveCount(0);
  await page.getByTestId('rule-step-add').click();
  await expect(page.locator('[data-testid^="rule-step-kind-"]')).toHaveText([/^Mark as read/, /^Archive/, /^Run a script/, /^Run an agent/, /^Prompt/]);
  await page.getByTestId('rule-step-kind-archive').click();
  await page.getByTestId('automation-save').click();
  await expect(page).toHaveURL(/\/dock\/stream_inbox/);
  await expect(page.getByTestId('message-tags-automations')).toHaveText('You have 1 automation');
  expect(await made()).toMatchObject([{ enabled: true, then: { steps: [{ ref: 'archive-conversation' }] } }]);

  // It does what it says: the next message that gets that tag leaves the Stream Inbox.
  await page.goto('/dock/stream_inbox');
  const [next] = await telegram.deliver([{ sender: `Maya ${stamp}`, text: `Another introduction ${stamp}` }]);
  await expect(row(page, next)).toBeVisible();
  await graph('post', `flow_message/${next.id}/run-once`, {});
  await expect(row(page, next)).toHaveCount(0);
  await expect(row(page, tom)).toBeVisible();
});

test('2 · with the wand: the row says Automating… until the automation is made', async ({ page }) => {
  const open = await menu(page, tom);
  await open.getByTestId('message-tags-automate').click();
  await open.getByTestId('message-automate-request').fill(ASK);
  await open.getByTestId('message-automate-submit').click();
  await expect(row(page, tom).getByTestId('message-automate-chip')).toHaveText('Automating…');
  await expect(open).toHaveCount(0);
  await expect(row(page, tom).getByTestId('message-automate-chip')).toHaveCount(0);
  expect(await made()).toMatchObject([{ enabled: true }]);
});

test('3 · with the helper: it fills in the form, and only Save saves', async ({ page }) => {
  await (await menu(page, tom)).getByTestId('message-tags-create-automation').click();
  await helper(page).getByRole('textbox').fill(ASK);
  await helper(page).getByRole('textbox').press('Enter');
  await expect(helper(page).getByTestId('entity-execution-stop')).toBeVisible();
  await expect(page.getByTestId('rule-step-0'), 'the form fills in while it works').toHaveAttribute('data-kind', 'prompt');
  await expect(helper(page).getByTestId('entity-execution-stop')).toBeVisible();
  await expect(page.getByTestId('rule-step-1')).toHaveAttribute('data-kind', 'archive');
  await expect(helper(page).getByTestId('entity-execution-stop')).toHaveCount(0);
  expect(await made()).toEqual([]);

  await page.reload();
  await expect(page.getByTestId('rule-step-1')).toHaveAttribute('data-kind', 'archive');
  await expect(helper(page)).toContainText('Press Save to turn it on');
  await helper(page).getByRole('textbox').fill('Save it for me');
  await helper(page).getByRole('textbox').press('Enter');
  await expect(helper(page)).toContainText('Press Save, at the bottom of the form');
  expect(await made(), 'the helper cannot save').toEqual([]);

  await page.getByTestId('automation-save').click();
  await expect(page.getByTestId('message-tags-automations')).toHaveText('You have 1 automation');
  const [saved] = await made();
  expect(saved.then.steps).toHaveLength(2);
  await page.goto(`/dock/automations?trigger=${saved.id}`);
  await expect(helper(page), 'the chat is the saved automation’s now').toContainText('Press Save to turn it on');
});

test('4 · a failed automation: from the tag to why it failed, and a fix to save', async ({ page }) => {
  const full = page.viewportSize()!;
  await page.setViewportSize(SHORT);
  const open = await menu(page, dana);
  await expect(open.getByTestId('message-tags-automations')).toHaveText('You have 3 automations');
  await open.getByTestId('message-tags-automations').click();
  const failed = open.locator('li').filter({ hasText: failing.name });
  await expect(failed).toContainText('Failed');
  await menuFits(open, 'message-tags-advanced');
  await page.setViewportSize(full);
  await failed.getByRole('button').first().click();
  await page.getByTestId('run-detail-automation').click();
  await expect(page.getByTestId('message-rule-page')).toHaveAttribute('data-automation-id', failing.id);
  await helper(page).getByRole('textbox').fill('Why did it fail?');
  await helper(page).getByRole('textbox').press('Enter');
  await expect(helper(page)).toContainText('It failed because: No template for this topic');
  await expect(page.getByTestId('rule-step-0')).toHaveAttribute('data-kind', 'prompt');
  expect((await graph<Rule>('get', `trigger/${failing.id}`)).then, 'only the form changed').toEqual(failing.then);

  await page.getByTestId('automation-save').click();
  await expect(page.getByTestId('message-tags-automations'), 'back on the message it came from').toHaveText('You have 3 automations');
  expect((await graph<Rule>('get', `trigger/${failing.id}`)).then).not.toEqual(failing.then);
});

test('5 · a message with no tag: the same menu, and a page with no tag filled in', async ({ page }) => {
  const open = await menu(page, noa);
  await expect(open).toContainText('No tags yet');
  await open.getByTestId('message-tags-create-automation').click();
  await expect(page.getByTestId('message-rule-page')).toBeVisible();
  await expect(page.getByTestId('message-rule-tags')).not.toContainText('stream_inbox');
  await expect(helper(page)).toBeVisible();
});

test('no real agent was started', () => {
  const log = process.env.MOCK_REAL_LAUNCHES;
  expect(log, 'run it with scripts/test_message_tags_browser.sh').toBeTruthy();
  expect(existsSync(log!) ? readFileSync(log!, 'utf8') : '').toBe('');
});

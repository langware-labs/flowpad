/** Walked in a real browser (tag_to_automation.md): an automation made
 * from a message's tag by hand and with the Vibe button, saved by the person and by the chat; a failed one explained;
 * a message with no tag; a chat that cannot start.
 * Run it with `MESSAGE_TAGS_SPECS=tag_to_automation bash scripts/test_message_tags_browser.sh`.
 */
import { existsSync, readFileSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { apiContext } from '../_shared/api';
import { navigateInApp } from '../_shared/navigation';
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
let failing: Rule, helper: Rule;

const row = (page: Page, message: Arrived) =>
  page.locator(`[data-testid="stream-inbox-conversation-row"][data-conversation-id="${message.conversation_id}"]`);
/** The Vibe chat, with the automation page beside it. */
const chat = (page: Page) => page.getByTestId('entity-execution-panel');
const form = (page: Page) => page.getByTestId('message-rule-page');
const working = (page: Page) => chat(page).getByTestId('entity-execution-stop');
async function say(page: Page, text: string) {
  await chat(page).getByRole('textbox').fill(text);
  await chat(page).getByRole('textbox').press('Enter');
}
/** The chat in the address. The page stays beside it as long as this is the same. */
const hostOf = (page: Page) => new URL(page.url()).searchParams.get('host');
async function inVibe(page: Page) {
  await expect(page).toHaveURL(/\/dock\/automations.*host=agentic_process-/);
  await expect(chat(page).getByRole('textbox')).toBeVisible();
  await expect(form(page)).toBeVisible();
  return hostOf(page)!;
}
/** What the row of this message says about its chat. */
const chipOf = (page: Page, message: Arrived) => row(page, message).getByTestId('message-automate-chip');
const chatsOn = async (message: Arrived) =>
  (await graph<Array<{ context_key?: string }>>('get', 'agentic_process')).filter((chat) => chat.context_key === `automate:${message.id}`);
/** The automations on a tag. Tom's has none before each test that makes one. */
const made = async (tag = INTRO) => (await graph<Rule[]>('get', 'trigger')).filter((rule) => rule.message_tags?.includes(tag));
/** The Stream Inbox, with the menu of this message's tag open. */
async function menu(page: Page, message: Arrived) {
  await navigateInApp(page, '/dock/stream_inbox');
  await row(page, message).getByTestId('message-tags-menu').click();
  const open = page.getByTestId('message-tags-picker');
  await expect(open).toBeVisible();
  return open;
}
/** The menu fits under its row in this window, but not once a part of it opens. */
const SHORT = { width: 1440, height: 600 };
const ruleTag = (page: Page, name: string) => page.getByTestId('message-rule-tags').locator(`[data-tag="${name}"]`);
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
  helper = await rule('Refund helper', REFUND, 'true');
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
  await expect(open.getByTestId('message-tags-manage')).toHaveCount(0);
  await open.getByTestId('message-tags-advanced').click();
  await expect(open.getByTestId('message-tags-manage')).toBeVisible();
  await menuFits(open, 'message-tags-close');
  await open.getByTestId('message-tags-close').click();
  await expect(open).toHaveCount(0);
  await page.setViewportSize(full);
  open = await menu(page, tom);
  await expect(open.getByTestId('message-tags-manage'), 'Advanced starts closed every time').toHaveCount(0);

  await open.getByTestId('message-tags-create-automation').click();
  await expect(ruleTag(page, INTRO)).toBeVisible();
  await expect(chat(page), 'on its own the page has no chat, only the button that opens one').toHaveCount(0);
  await expect(page.getByTestId('automation-vibe')).toBeVisible();
  await page.getByTestId('rule-step-add').click();
  await expect(page.locator('[data-testid^="rule-step-kind-"]')).toHaveText([/^Mark as read/, /^Archive/, /^Find the pull request/, /^Run a script/, /^Run an agent/, /^Prompt/]);
  await page.getByTestId('rule-step-kind-archive').click();
  await page.getByTestId('automation-save').click();
  await expect(page).toHaveURL(/\/dock\/stream_inbox/);
  await expect(page.getByTestId('message-tags-automations')).toHaveText('Automations');
  expect(await made()).toMatchObject([{ enabled: true, then: { steps: [{ ref: 'archive-conversation' }] } }]);

  // It does what it says: the next message that gets that tag leaves the Stream Inbox.
  await navigateInApp(page, '/dock/stream_inbox');
  const [next] = await telegram.deliver([{ sender: `Maya ${stamp}`, text: `Another introduction ${stamp}` }]);
  await expect(row(page, next)).toBeVisible();
  await graph('post', `flow_message/${next.id}/run-once`, {});
  await expect(row(page, next)).toHaveCount(0);
  await expect(row(page, tom)).toBeVisible();
});

test('2 · with the Vibe button: the chat fills in the form, and the person saves', async ({ page }) => {
  const open = await menu(page, tom);
  await open.getByTestId('message-tags-automate').dblclick();
  const host = await inVibe(page);
  await expect(ruleTag(page, INTRO)).toBeVisible();
  await expect(chat(page)).toContainText('What should happen with messages like this?');
  await expect(working(page), 'nothing runs until the person writes').toHaveCount(0);
  expect(await chatsOn(tom), 'a double click opens one chat').toHaveLength(1);

  // Nobody wrote in it: the message says nothing. The button opens the same chat again.
  await navigateInApp(page, '/dock/stream_inbox');
  await expect(row(page, tom)).toBeVisible();
  await expect(chipOf(page, tom)).toHaveCount(0);
  await (await menu(page, tom)).getByTestId('message-tags-automate').click();
  expect(await inVibe(page)).toBe(host);

  await say(page, ASK);
  await expect(page.getByTestId('rule-step-0'), 'the form fills in while it works').toHaveAttribute('data-kind', 'prompt');
  await expect(working(page)).toBeVisible();
  // Typed by hand while the chat works: it stays, through the end of the turn and the next one.
  await page.getByTestId('message-rule-add-condition').click();
  await page.getByTestId('message-rule-catch-text').fill('asks for a call');
  await expect(page.getByTestId('rule-step-1')).toHaveAttribute('data-kind', 'archive');
  await expect(working(page)).toHaveCount(0);
  expect(await made(), 'the chat was not asked to save').toEqual([]);
  await say(page, 'What does it do?');
  await expect(chat(page), 'the chat knows what was typed').toContainText('only if it asks for a call. It is not saved yet.');
  await expect(page.getByTestId('message-rule-catch-text')).toHaveValue('asks for a call');

  await page.reload();
  expect(await inVibe(page)).toBe(host);
  await expect(page.getByTestId('rule-step-1')).toHaveAttribute('data-kind', 'archive');
  await expect(chat(page)).toContainText('Press Save to turn it on');

  await page.getByTestId('automation-save').click();
  await expect(form(page)).not.toHaveAttribute('data-automation-id', 'new');
  expect(await inVibe(page), 'Save stays in the chat').toBe(host);
  const [saved] = await made();
  expect(saved.enabled).toBe(true);
  expect(saved.then.steps).toHaveLength(2);
  await expect(form(page)).toHaveAttribute('data-automation-id', saved.id);

  // Moving inside the page, and Back, stay in the chat.
  await page.getByTestId('automation-back').click();
  await expect(form(page)).toHaveCount(0);
  expect(hostOf(page)).toBe(host);
  await page.goBack();
  await expect(form(page)).toHaveAttribute('data-automation-id', saved.id);

  // Made: the row is quiet. On its own, the automation's page opens the chat that made it.
  await navigateInApp(page, '/dock/stream_inbox');
  await expect(row(page, tom)).toBeVisible();
  await expect(chipOf(page, tom)).toHaveCount(0);
  await navigateInApp(page, `/dock/automations?trigger=${saved.id}`);
  await page.getByTestId('automation-vibe').click();
  expect(await inVibe(page)).toBe(host);
  await expect(chat(page)).toContainText('Press Save to turn it on');
});

test('3 · whatever the page can do, the chat can do: save, and switch it off', async ({ page }) => {
  await (await menu(page, tom)).getByTestId('message-tags-automate').click();
  const host = await inVibe(page);
  const vibe = page.url();
  await say(page, 'Archive them. Save it and turn it on.');
  await expect(working(page)).toBeVisible();
  await navigateInApp(page, '/dock/stream_inbox');
  await expect(chipOf(page, tom), 'the message says how its chat goes').toHaveText('Automating…');
  await navigateInApp(page, vibe);
  await expect(chat(page)).toContainText('Saved, and it is on.');
  const [saved] = await made();
  expect(saved).toMatchObject({ enabled: true, then: { steps: [{ ref: 'archive-conversation' }] } });
  await expect(form(page), 'the page beside becomes the saved automation').toHaveAttribute('data-automation-id', saved.id);
  expect(hostOf(page)).toBe(host);
  await expect(page.getByTestId('automation-save'), 'nothing is left to save').toBeDisabled();

  const [next] = await telegram.deliver([{ sender: `Lea ${stamp}`, text: `One more introduction ${stamp}` }]);
  await graph('post', `flow_message/${next.id}/run-once`, {});
  await expect.poll(async () => (await graph<{ archived?: boolean }>('get', `conversation/${next.conversation_id}`)).archived, 'it does its job').toBe(true);

  await expect(page.getByTestId('message-rule-enabled')).toBeChecked();
  await say(page, 'Turn it off');
  await expect(page.getByTestId('message-rule-enabled'), 'the switch follows').not.toBeChecked();
  expect(await made()).toMatchObject([{ enabled: false }]);
});

test('4 · a failed automation: from the tag to why it failed, and a fix to save', async ({ page }) => {
  const full = page.viewportSize()!;
  await page.setViewportSize(SHORT);
  const open = await menu(page, dana);
  await expect(open.getByTestId('message-tags-automations')).toHaveText('Automations');
  const failed = open.locator('li[data-status="failed"]');
  await expect(failed).toContainText('Failed');
  await expect(failed, 'what it does, not its name').toContainText('run the script');
  await menuFits(open, 'message-tags-advanced');
  await page.setViewportSize(full);
  await failed.getByRole('button').first().click();
  await page.getByTestId('run-detail-automation').click();
  await expect(page.getByTestId('message-rule-page')).toHaveAttribute('data-automation-id', failing.id);
  await page.getByTestId('automation-vibe').click();
  await inVibe(page);
  await expect(chat(page)).toContainText('Ask about this automation, or say what to change');
  await say(page, 'Why did it fail?');
  await expect(chat(page)).toContainText('It failed because: No template for this topic');
  await expect(page.getByTestId('rule-step-0')).toHaveAttribute('data-kind', 'prompt');
  expect((await graph<Rule>('get', `trigger/${failing.id}`)).then, 'only the form changed').toEqual(failing.then);

  await page.getByTestId('automation-save').click();
  await expect.poll(async () => (await graph<Rule>('get', `trigger/${failing.id}`)).then).not.toEqual(failing.then);
  await inVibe(page);
  await page.getByTestId('message-rule-back').click();
  await expect(page.getByTestId('message-tags-automations'), 'back on the message it came from').toHaveText('Automations');
  expect(hostOf(page), 'out of the chat').toBeNull();
});

test('5 · a message with no tag, from the message itself: its button and its menu open the same chat', async ({ page }) => {
  const open = await menu(page, noa);
  await expect(open).toContainText('No tags yet');
  await navigateInApp(page, `/dock/conversation/${noa.conversation_id}`);
  const bubble = page.getByTestId(`message-bubble-${noa.id}`);
  await bubble.getByTestId('message-automate-button').click();
  const host = await inVibe(page);
  await expect(page.getByTestId('message-rule-tags').locator('[data-tag]')).toHaveCount(0);
  await navigateInApp(page, `/dock/conversation/${noa.conversation_id}`);
  await bubble.getByTestId('message-actions-menu').click();
  await page.getByTestId('message-automate').click();
  expect(await inVibe(page)).toBe(host);
});

test('6 · the chat cannot start: it says so, and the button works again', async ({ page }) => {
  const open = await menu(page, dana);
  const create = '**/createProcess*';
  await page.route(create, (route) => route.fulfill({ status: 500, json: { status: 'fail', message: 'No room for another session' } }));
  await open.getByTestId('message-tags-automate').click();
  await expect(page.getByText('Could not start the session')).toBeVisible();
  await expect(page.getByText('No room for another session')).toBeVisible();
  await page.unroute(create);
  await open.getByTestId('message-tags-automate').click();
  await inVibe(page);
  await expect(ruleTag(page, REFUND)).toBeVisible();
});

test('7 · the tag has automations already: browse them, and change one instead of making another', async ({ page }) => {
  const before = (await made(REFUND)).map((rule) => rule.id).sort();
  await (await menu(page, dana)).getByTestId('message-tags-create-automation').click();
  const list = page.getByTestId('message-rule-tag-automations');
  await expect(list.getByRole('listitem')).toHaveCount(before.length);
  await page.getByTestId('rule-step-add').click();
  await page.getByTestId('rule-step-kind-archive').click();

  await list.getByTestId(`tag-automation-${helper.id}`).click();
  await expect(form(page)).toHaveAttribute('data-automation-id', helper.id);
  await page.getByTestId('rule-step-add').click();
  await page.getByTestId('rule-step-kind-mark_read').click();
  await list.getByTestId(`tag-automation-${failing.id}`).click();
  await expect(form(page)).toHaveAttribute('data-automation-id', failing.id);
  await expect(list.getByTestId(`tag-automation-${helper.id}`)).toContainText('Not saved');
  await list.getByTestId('tag-automation-new').click();
  await expect(form(page)).toHaveAttribute('data-automation-id', 'new');
  await expect(page.getByTestId('rule-step-0'), 'the new one is as it was left').toHaveAttribute('data-kind', 'archive');

  await page.goBack();
  await page.goBack();
  await expect(form(page), 'Back walks the same way').toHaveAttribute('data-automation-id', helper.id);
  await expect(page.getByTestId('rule-step-1')).toHaveAttribute('data-kind', 'mark_read');
  await page.getByTestId('automation-save').click();
  await expect(page).toHaveURL(/\/dock\/stream_inbox/);
  await expect(page.getByTestId('message-tags-automations')).toHaveText('Automations');
  expect((await made(REFUND)).map((rule) => rule.id).sort(), 'none was made').toEqual(before);
  expect((await graph<Rule>('get', `trigger/${helper.id}`)).then.steps).toHaveLength(2);
});

test('no real agent was started', () => {
  const log = process.env.MOCK_REAL_LAUNCHES;
  expect(log, 'run it with scripts/test_message_tags_browser.sh').toBeTruthy();
  expect(existsSync(log!) ? readFileSync(log!, 'utf8') : '').toBe('');
});

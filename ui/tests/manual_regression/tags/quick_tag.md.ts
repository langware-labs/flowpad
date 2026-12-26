/** Every operation of the quick tag edit, at every place that has it — see quick_tag.md. */
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';

import { apiContext } from '../_shared/api';
import { graphCall, skipLlmSetup } from '../_shared/conversation';
import { telegramDouble, type Arrived } from '../automations/telegram-double';
import { block, byId, deleteSeeded, open, seed } from './_docs';

let api: APIRequestContext;
let telegram: Awaited<ReturnType<typeof telegramDouble>>;
let root = ''; // the branch messages are classified into
let branch = '';
let refunds = '';

test.beforeAll(async () => {
  api = await apiContext();
  telegram = await telegramDouble(api, `Quick tag edit ${Date.now()}`);
});
test.afterAll(async () => {
  await telegram?.stop();
  await api?.dispose();
});

test.beforeEach(async ({ request, page }) => {
  await skipLlmSetup(page);
  ({ root } = await graphCall<{ root: string }>(request, 'get', '/graph/flow_message/classification-settings'));
  branch = `${root}.qa_quick_${Date.now()}`;
  refunds = `${branch}.billing.refunds`;
  for (const name of [refunds, `${refunds}.partial`, `${branch}.shipping`]) {
    await graphCall(request, 'post', '/graph/tag/define', { name });
  }
});

test.afterEach(async ({ request }) => {
  await deleteSeeded(request);
  const { tags } = await graphCall<{ tags: { name: string; id: string | null }[] }>(request, 'get', '/graph/tag/tree');
  const mine = tags.filter(({ id, name }) => id && (name.startsWith(branch) || name.includes('qa_new_')));
  for (const { name } of mine.reverse()) await graphCall(request, 'post', '/graph/tag/remove', { name });
});

/** A message that just arrived, with these tags. */
async function message(request: APIRequestContext, tags: string[]) {
  const [{ id }] = await telegram.deliver([{ sender: 'Dana', text: `Where is my refund? ${branch}` }]);
  for (const tag of tags) await graphCall(request, 'post', `/graph/flow_message/${id}/tags/${tag}`);
  const stored = async () => (await graphCall<Arrived>(request, 'get', `/graph/flow_message/${id}`)).tags;
  return { id, stored };
}

const menu = (page: Page) => byId(page, 'quick-tag-menu');
/** From the pencil in the tag to the menu, with the tags in it. */
async function openMenu(page: Page, tag: Locator) {
  await tag.hover();
  await tag.locator('.tag-pen').click();
  await expect(menu(page).getByRole('option').first()).toBeVisible();
}

/** What can be done to the one tag of a thing. `at` is its pill, `stored` the tag as it is kept, `top` the level a tag
 *  with no parent goes to. */
function changes(page: Page, at: () => Locator, stored: () => Promise<string>, top: string) {
  const now = async (name: string) => {
    await expect(menu(page)).toHaveCount(0);
    await expect(at()).toHaveText(name.split('.').at(-1)!);
    await expect.poll(stored).toBe(name);
  };
  const type = async (text: string) => {
    await openMenu(page, at());
    await byId(page, 'quick-tag-field').fill(text);
  };
  return {
    async toAnotherTag() {
      for (const name of [`${refunds}.partial`, refunds, `${branch}.shipping`]) {
        await openMenu(page, at());
        await byId(page, `quick-tag-tag-${name}`).click();
        await now(name);
      }
      await type(refunds);
      await page.keyboard.press('Enter');
      await now(refunds);
    },
    async toANewTag() {
      const stamp = Date.now();
      await type(`policy${stamp}`);
      const places = [refunds, `${branch}.billing`, branch].map((parent) => `${parent}.policy${stamp}`);
      for (const name of places) await expect(byId(page, `quick-tag-new-${name}`)).toBeVisible();
      await page.keyboard.press('Enter');
      await now(places[0]);
      for (const name of [`${branch}.terms${stamp}`, `${top}qa_new_${stamp}`]) {
        await type(name.split('.').at(-1)!);
        await byId(page, `quick-tag-new-${name}`).click();
        await now(name);
      }
      // Written in the row of its place. The tag is on the top level of its place now, with nothing above it.
      for (const [parent, name] of [
        [top.slice(0, -1), `${top}qa_new_beside${stamp}`],
        [`${top}qa_new_beside${stamp}`, `${top}qa_new_beside${stamp}.under${stamp}`],
      ]) {
        await openMenu(page, at());
        await byId(page, `quick-tag-add-${parent}`).click();
        await page.keyboard.type(name.split('.').at(-1)!);
        await page.keyboard.press('Enter');
        await now(name);
      }
    },
  };
}

const tagIn = (file: string) => readFileSync(file, 'utf8').match(/^tag: (.+)$/m)![1];

test.describe('a statements card, down to its file', () => {
  const card = async (page: Page, request: APIRequestContext) => {
    const doc = await seed(request, branch.split('.').at(-1)!, `# Answers\n\n${block(refunds, ['stated'])}`);
    await open(page, doc, 'editor');
    const pill = () => page.locator('.fence-render-tag .tag-pill');
    return changes(page, pill, () => Promise.resolve(tagIn(doc.assetRef)), '');
  };
  test('gets another tag', async ({ page, request }) => (await card(page, request)).toAnotherTag());
  test('gets a new tag', async ({ page, request }) => (await card(page, request)).toANewTag());
});

test('a message gets another tag and a new one, down to the database', async ({ page, request }) => {
  const { id, stored } = await message(request, [refunds]);
  await page.goto(`/dock/stream_inbox?message_tags=${id}:picker`);
  const pill = () => byId(page, 'message-picker-tags').locator('.tag-pill');
  const change = changes(page, pill, async () => (await stored()).join(), `${root}.`);
  await change.toAnotherTag();
  await change.toANewTag();
});

test('a rename reaches everything, with unsaved text in the document', async ({ page, request }) => {
  const doc = await seed(request, branch.split('.').at(-1)!, `# Answers\n\nIntro.\n\n${block(refunds, ['stated'])}`);
  const other = await seed(request, `${branch.split('.').at(-1)!}_other`, `# Terms\n\n${block(refunds, ['stated'])}`);
  const written = () => readFileSync(doc.assetRef, 'utf8');
  await open(page, doc, 'editor');
  const pill = page.locator('.fence-render-tag .tag-pill');
  const rename = async (to: string) => {
    await openMenu(page, pill);
    await byId(page, 'quick-tag-edit').click();
    await expect(byId(page, 'tag-edit-places')).toHaveCount(0);
    await byId(page, 'tag-edit-name').fill(to);
    await expect(byId(page, 'tag-edit-places')).toHaveText('Renames it in 2 places');
    await menu(page).getByRole('button', { name: 'Save', exact: true }).click();
    await expect(menu(page)).toHaveCount(0);
    await expect(pill).toHaveText(to);
    expect(tagIn(doc.assetRef)).toBe(`${branch}.billing.${to}`);
    expect(tagIn(other.assetRef)).toBe(`${branch}.billing.${to}`);
  };

  await page.getByText('Intro.').click();
  await page.keyboard.press('End');
  await page.keyboard.type(' Written just now.');
  await rename('returns');
  await openMenu(page, pill);
  await expect(byId(page, `quick-tag-tag-${branch}.billing.returns.partial`)).toBeVisible(); // it moved along
  await page.keyboard.press('Escape');
  expect(written()).toContain('Intro. Written just now.');
  expect(written()).toContain('  - text: A rule.\n    basis: stated');
  await rename('refunds');
  // The document goes on being edited from what is in the file now.
  await page.getByText('Written just now.').click();
  await page.keyboard.press('End');
  await page.keyboard.type(' And after.');
  await expect.poll(written).toContain('Written just now. And after.');
  expect(tagIn(doc.assetRef)).toBe(refunds);
});

test('a Stream Inbox row, a message, an item and an automation', async ({ page, request }) => {
  const shipping = `${branch}.shipping`;
  const { id, stored } = await message(request, [refunds, shipping]);
  await page.goto('/dock/stream_inbox');
  await openMenu(page, page.locator(`[data-testid=stream-inbox-message-tags] .tag-pill[data-tag="${refunds}"]`));
  await expect(byId(page, `quick-tag-tag-${shipping}`)).toHaveAttribute('aria-disabled', 'true');
  await byId(page, `quick-tag-tag-${branch}.billing`).click();
  await expect.poll(stored).toEqual([`${branch}.billing`, shipping]);
  await expect(byId(page, 'message-tags-picker')).toHaveCount(0);

  await page.goto(`/dock/stream_inbox?message_tags=${id}:picker`);
  const tags = byId(page, 'message-picker-tags');
  await tags.getByTestId('tag-add').click();
  await byId(page, 'quick-tag-field').fill(refunds);
  await page.keyboard.press('Enter');
  await expect.poll(stored).toEqual([`${branch}.billing`, shipping, refunds]);
  await tags.getByRole('button', { name: `Remove tag ${shipping}` }).click();
  await expect.poll(stored).toEqual([`${branch}.billing`, refunds]);

  const doc = await seed(request, branch.split('.').at(-1)!, '# No tags yet');
  await open(page, doc, 'view');
  await byId(page, 'top-nav-crumb-details-trigger').click();
  await byId(page, 'top-nav-crumb-details').getByTestId('quick-tag-field').fill(refunds);
  await page.keyboard.press('Enter');
  await expect(byId(page, `tag-pen-${refunds}`)).toBeAttached();
  await expect.poll(() => readFileSync(doc.assetRef, 'utf8')).toContain(refunds);

  await page.goto(`/dock/automations?creating=message&tag=${refunds}`);
  const waitsFor = byId(page, 'message-rule-tags').locator('.tag-pill');
  await openMenu(page, waitsFor);
  await byId(page, `quick-tag-tag-${shipping}`).click();
  await expect(waitsFor).toHaveText('shipping');
});

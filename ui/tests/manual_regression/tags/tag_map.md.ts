/** From a map an agent shows to tags in the project: see tag_map.md. */
import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

import { REPO_ROOT } from '../_shared/api';
import { graphCall } from '../_shared/conversation';
import { createVibeFixture, destroyVibeFixture, openVibe, type VibeFixture } from '../vibe/_helpers';

const SCRIPT = 'flow_sdk/system_projects/flowpad_assistant/.claude/skills/langit/scripts/tag_map_ctl.py';
const MAP = {
  subject: 'What sessions leave',
  tags: [
    { name: 'leftover', title: 'Leftover', description: 'Work that is left.' },
    { name: 'leftover.missing', title: 'Missing', description: 'Not there.' },
    { name: 'leftover.missing.test', title: 'Test', description: 'No test.' },
    { name: 'leftover.fragile', title: 'Fragile', description: 'Breaks next time.' },
    {
      name: 'leftover.fragile.copy',
      title: 'Copy',
      description: 'Kept in two places.',
      items: ['docs/gift-cards.md', 'docs/refunds.md'],
    },
    {
      name: 'leftover.fragile.guess',
      title: 'Guess',
      description: 'Nobody guarantees it.',
      items: ['docs/refunds.md'],
    },
  ],
};

let shop: VibeFixture;
const file = (name: string) => path.join(shop.root, name);
/** The skill's script, run as this session's agent runs it. */
function show(map: object, at = 'map.json'): { problems: string[]; map?: string } {
  writeFileSync(path.resolve(shop.root, at), JSON.stringify(map));
  const scope = JSON.stringify([{ type: 'agentic_process', id: shop.processId }]);
  return JSON.parse(
    execFileSync(
      'uv',
      ['run', '--no-sync', '--project', REPO_ROOT, 'python', path.join(REPO_ROOT, SCRIPT), 'show', at],
      {
        cwd: shop.root,
        env: { ...process.env, FLOWPAD_EXECUTION_SCOPE: scope },
        encoding: 'utf8',
      },
    ),
  );
}

test.beforeEach(async ({ request }) => {
  shop = await createVibeFixture(request, 'tag-map');
  const project = shop.projectId;
  mkdirSync(file('docs'));
  writeFileSync(
    file('docs/gift-cards.md'),
    '---\ntitle: Gift cards\ntags:\n- leftover.missing.test\n---\n# Gift cards\n',
  );
  writeFileSync(file('docs/refunds.md'), '---\ntitle: Refunds\ntags: []\n---\n# Refunds\n');
  await graphCall(
    request,
    'post',
    `/graph/compute_node/@local/fs-records/index?type=markdown&user=false&projects=${project}`,
  );
  for (const name of ['leftover', 'leftover.missing', 'leftover.missing.test'])
    await graphCall(request, 'post', '/graph/tag/edit', { name, project, status: 'stated' });
});
test.afterEach(async ({ request }) => {
  const { tags } = await graphCall<{ tags: { id: string | null; name: string }[] }>(
    request,
    'get',
    `/graph/tag/tree?project=${shop.projectId}`,
  );
  for (const { id, name } of tags)
    if (id && /^leftover\b/.test(name)) await request.delete(`/api/v1/graph/tag/${id}`).catch(() => undefined);
  await destroyVibeFixture(request, shop);
});

const card = (page: Page, name: string) => page.locator(`[data-testid=tag-map-card][data-tag="${name}"]`);

test('from the map to the project', async ({ page, request }) => {
  const tree = async () => {
    const { tags } = await graphCall<{ tags: { name: string; status: string; count: number; system: boolean }[] }>(
      request,
      'get',
      `/graph/tag/tree?project=${shop.projectId}`,
    );
    return Object.fromEntries(tags.filter((tag) => !tag.system).map((tag) => [tag.name, `${tag.status} ${tag.count}`]));
  };
  const before = await tree();
  await openVibe(page, shop.processId);
  const { problems, map } = show(MAP);
  expect(problems).toEqual([]);
  const inFile = (): { tags: { name: string; description: string | null; items: string[] }[] } =>
    JSON.parse(readFileSync(map!, 'utf8'));
  const names = () => inFile().tags.map(({ name }) => name);

  const on = (name: string, id: string) => card(page, name).getByTestId(`tag-map-${id}`);
  const edit = (name: string) => card(page, name).getByRole('button', { name: 'Edit' }).click();
  const form = page.getByTestId('tag-edit');
  const said = page.getByTestId('tag-map-said');
  await expect(page.getByRole('heading', { name: MAP.subject })).toBeVisible();
  await expect(page.getByTestId('top-nav-address')).toContainText(MAP.subject);
  await expect(card(page, 'leftover.missing.test')).toHaveAttribute('data-status', 'stated');
  await expect(on('leftover.missing.test', 'docs')).toHaveText('1 document');
  await expect(said).toHaveText('3 new, not saved until you approve');

  await edit('leftover.missing.test');
  await form.getByTestId('tag-edit-name').fill('auto-test');
  await expect(form.getByTestId('tag-edit-places')).toHaveText('Renames it in 1 place');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(card(page, 'leftover.missing.auto-test')).toBeVisible();
  expect(readFileSync(file('docs/gift-cards.md'), 'utf8')).toContain('- leftover.missing.auto-test');

  await edit('leftover.fragile');
  await form.getByTestId('tag-edit-name').fill('weak');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(card(page, 'leftover.weak.guess')).toBeVisible();
  expect(names()).toEqual(expect.arrayContaining(['leftover.weak', 'leftover.weak.copy', 'leftover.weak.guess']));

  await page.getByTestId('stream-inbox-tag-add-leftover.weak').click();
  await page.getByTestId('stream-inbox-tag-child-name').fill('copy');
  await expect(page.getByText('leftover.weak.copy is already on this map')).toBeVisible();
  await expect(page.getByTestId('stream-inbox-tag-child-save')).toBeDisabled();
  await page.getByTestId('stream-inbox-tag-child-name').fill('date');
  await page.getByTestId('stream-inbox-tag-child-save').click();
  await expect(on('leftover.weak.date', 'approve')).toBeVisible();

  await edit('leftover.weak.date');
  await form.getByLabel('Description').fill('A date in the code.');
  const now = inFile();
  now.tags.find(({ name }) => name === 'leftover.weak.guess')!.description = 'Said by nobody.';
  expect(show(now, map).problems).toEqual([]);
  await expect(card(page, 'leftover.weak.guess')).toContainText('Said by nobody.');
  await expect(form.getByLabel('Description')).toHaveValue('A date in the code.');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(form).toHaveCount(0); // closed: it is saved
  await expect(card(page, 'leftover.weak.date')).toContainText('A date in the code.');
  expect(inFile().tags.map(({ description }) => description)).toEqual(
    expect.arrayContaining(['Said by nobody.', 'A date in the code.']),
  );

  await on('leftover.weak.guess', 'delete').click();
  await page.getByRole('button', { name: 'Delete' }).last().click();
  await expect(card(page, 'leftover.weak.guess')).toHaveCount(0);
  expect(names()).not.toContain('leftover.weak.guess');
  await on('leftover.weak.copy', 'docs').click();
  await card(page, 'leftover.weak.copy').getByRole('button', { name: 'Refunds' }).click();
  await expect(page.getByRole('heading', { name: 'Refunds' })).toBeVisible();
  await expect(page).not.toHaveURL(/agentic_process-/); // in its own tab, not beside the chat
  await page.getByTestId('top-nav-back').click();
  await expect(card(page, 'leftover.weak.copy')).toHaveAttribute('data-on', 'true');
  await page.reload();
  await expect(said).toHaveText('3 new, not saved until you approve');
  await expect(card(page, 'leftover.weak.guess')).toHaveCount(0);
  expect(await tree()).toEqual({
    ...before,
    'leftover.missing.test': undefined,
    'leftover.missing.auto-test': 'stated 1',
  });

  const row = (name: string) =>
    page.locator('.tag-tree-row', { has: page.getByTestId(`stream-inbox-tag-row-${name}`) });
  await row('leftover.weak.date').dragTo(row('leftover.missing'));
  await expect(card(page, 'leftover.missing.date')).toBeVisible();
  expect(names()).toContain('leftover.missing.date');
  await row('leftover.missing.date').dragTo(row('leftover.weak'));
  await expect(card(page, 'leftover.weak.date')).toBeVisible();
  await row('leftover.missing.auto-test').dragTo(row('leftover'));
  await page.getByTestId('tag-move-confirm-confirm').click();
  await expect(card(page, 'leftover.auto-test')).toHaveAttribute('data-status', 'stated');
  expect(readFileSync(file('docs/gift-cards.md'), 'utf8')).toContain('- leftover.auto-test');

  const both = () => ['docs/gift-cards.md', 'docs/refunds.md'].map((name) => readFileSync(file(name), 'utf8'));
  const waiting = () => inFile().tags.flatMap(({ name, items }) => items.map((item) => `${name} ${item}`));
  const asWas = [await tree(), both(), waiting()];
  const turn = async (name: string, on: boolean) => {
    await row(name).getByRole('switch', { name: 'Approve', checked: !on }).click();
    await expect(row(name).getByRole('switch', { name: 'Approve', checked: on })).toBeEnabled();
  };
  const approved = async () => {
    await expect(said).toHaveText('1 new, not saved until you approve · 2 saved');
    await expect(card(page, 'leftover.weak.copy')).toHaveAttribute('data-status', 'stated');
    expect(await tree()).toMatchObject({ 'leftover.weak': 'stated 0', 'leftover.weak.copy': 'stated 2' });
    for (const text of both()) expect(text).toContain('- leftover.weak.copy');
    expect(Object.keys(await tree())).not.toContain('leftover.weak.date');
  };
  await turn('leftover.weak', true);
  await expect(said).toHaveText('2 new, not saved until you approve · 1 saved');
  expect(Object.keys(await tree()).filter((name) => name.startsWith('leftover.weak'))).toEqual(['leftover.weak']);
  await turn('leftover.weak.copy', true);
  await approved();
  await turn('leftover.weak', false);
  await expect(card(page, 'leftover.weak')).toHaveAttribute('data-status', 'new');
  await expect(card(page, 'leftover.weak.copy')).toHaveAttribute('data-status', 'stated');
  await turn('leftover.weak.copy', false);
  await expect(said).toHaveText('3 new, not saved until you approve');
  expect([await tree(), both(), waiting()]).toEqual(asWas);

  await on('leftover.weak', 'delete').click();
  await page.getByRole('button', { name: 'Delete' }).last().click();
  await expect(card(page, 'leftover.weak')).toHaveAttribute('data-status', '');
  await expect(card(page, 'leftover.weak.copy')).toHaveAttribute('data-status', 'new');
  await edit('leftover.weak');
  await form.getByLabel('Description').fill('It can break.');
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(card(page, 'leftover.weak')).toHaveAttribute('data-status', 'new');
  expect(Object.keys(await tree())).not.toContain('leftover.weak');
  await expect(on('leftover.weak', 'approve')).toHaveText('Approve all 3');
  await on('leftover.weak.copy', 'approve').click();
  await approved();

  await on('leftover.auto-test', 'delete').click();
  await page.getByRole('button', { name: 'Delete' }).last().click();
  await expect(card(page, 'leftover.auto-test')).toHaveAttribute('data-status', '');
  expect(readFileSync(file('docs/gift-cards.md'), 'utf8')).toContain('- leftover.auto-test');

  await page.getByTestId('tag-map-approve-all').click();
  await expect(said).toHaveText('All 6 tags are saved');
  expect(await tree()).toMatchObject({ 'leftover.weak.date': 'stated 0' });
  expect(inFile().tags.flatMap(({ items }) => items)).toEqual([]);
});

test('a map that cannot be shown opens nothing', () => {
  const leaf = { description: 'x', items: ['docs/refunds.md'] };
  const wrong = show({ subject: 'x', tags: [{ ...leaf, name: 'system.mine' }] });
  expect(wrong.problems.join()).toContain('system.mine');
  expect(wrong.map).toBeFalsy();
  const lost = show({ subject: 'x', tags: [{ name: 'lost', description: 'x', items: ['gone.md'] }] });
  expect(lost.problems.join()).toContain('gone.md');
  expect(lost.map).toBeFalsy();
});

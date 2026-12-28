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
    { name: 'debt', title: 'Debt', description: 'Work that is left.' },
    { name: 'debt.missing', title: 'Missing', description: 'Not there.' },
    { name: 'debt.missing.test', title: 'Test', description: 'No test.' },
    { name: 'debt.fragile', title: 'Fragile', description: 'Breaks next time.' },
    {
      name: 'debt.fragile.copy',
      title: 'Copy',
      description: 'Kept in two places.',
      items: ['docs/gift-cards.md', 'docs/refunds.md'],
    },
    { name: 'debt.fragile.guess', title: 'Guess', description: 'Nobody guarantees it.', items: ['docs/refunds.md'] },
  ],
};

let shop: VibeFixture;
const file = (name: string) => path.join(shop.root, name);
/** The skill's script, run as this session's agent runs it. */
function ctl(verb: string, map: object): { problems: string[]; page?: string } {
  writeFileSync(file('map.json'), JSON.stringify(map));
  const scope = JSON.stringify([{ type: 'agentic_process', id: shop.processId }]);
  return JSON.parse(
    execFileSync(
      'uv',
      ['run', '--no-sync', '--project', REPO_ROOT, 'python', path.join(REPO_ROOT, SCRIPT), verb, 'map.json'],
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
  writeFileSync(file('docs/gift-cards.md'), '---\ntitle: Gift cards\ntags:\n- debt.missing.test\n---\n# Gift cards\n');
  writeFileSync(file('docs/refunds.md'), '---\ntitle: Refunds\ntags: []\n---\n# Refunds\n');
  await graphCall(
    request,
    'post',
    `/graph/compute_node/@local/fs-records/index?type=markdown&user=false&projects=${project}`,
  );
  for (const name of ['debt', 'debt.missing', 'debt.missing.test'])
    await graphCall(request, 'post', '/graph/tag/edit', { name, project, status: 'stated' });
});
test.afterEach(async ({ request }) => {
  const { tags } = await graphCall<{ tags: { id: string | null; name: string }[] }>(
    request,
    'get',
    `/graph/tag/tree?project=${shop.projectId}`,
  );
  for (const { id, name } of tags)
    if (id && /^debt\b/.test(name)) await request.delete(`/api/v1/graph/tag/${id}`).catch(() => undefined);
  await destroyVibeFixture(request, shop);
});

const page_ = (page: Page) => page.frameLocator('iframe[src*="app.html"]');
const card = (page: Page, name: string) => page_(page).locator(`[data-testid=langit-map-tag][data-tag="${name}"]`);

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
  expect(ctl('show', MAP).problems).toEqual([]);

  const on = (name: string, id: string) => card(page, name).getByTestId(`langit-map-${id}`);
  const said = page_(page).getByTestId('langit-map-said');
  await expect(card(page, 'debt.missing.test')).toHaveAttribute('data-status', 'stated');
  await expect(on('debt.missing.test', 'docs')).toHaveText('On 1 document');
  await expect(said).toHaveText('3 new, not saved until you approve');
  expect(await tree()).toEqual(before);

  await on('debt.missing.test', 'edit').click();
  const form = page_(page).getByTestId('tag-edit');
  await form.getByTestId('tag-edit-name').fill('auto-test');
  await expect(form.getByTestId('tag-edit-places')).toHaveText('Renames it in 1 place');
  await form.getByTestId('tag-edit-save').click();
  await expect(card(page, 'debt.missing.auto-test')).toBeVisible();
  expect(readFileSync(file('docs/gift-cards.md'), 'utf8')).toContain('- debt.missing.auto-test');

  await on('debt.fragile.guess', 'reject').click();
  await on('debt.fragile.copy', 'docs').click();
  await card(page, 'debt.fragile.copy').getByRole('button', { name: 'Refunds' }).click();
  await expect(page.getByRole('heading', { name: 'Refunds' })).toBeVisible();
  await expect(page).not.toHaveURL(/agentic_process-/); // in its own tab, not beside the chat
  await page.getByTestId('top-nav-back').click();
  await expect(on('debt.fragile.copy', 'docs')).toHaveAttribute('aria-expanded', 'true');
  await page.reload();
  await expect(card(page, 'debt.fragile.guess')).toHaveAttribute('data-status', 'rejected');

  await on('debt.fragile.copy', 'approve').click();
  await expect(card(page, 'debt.fragile.copy')).toHaveAttribute('data-status', 'stated');
  await expect(said).toContainText('1 rejected');
  expect(await tree()).toMatchObject({ 'debt.fragile': 'stated 0', 'debt.fragile.copy': 'stated 2' });
  for (const name of ['docs/gift-cards.md', 'docs/refunds.md'])
    expect(readFileSync(file(name), 'utf8')).toContain('- debt.fragile.copy');
  expect(readFileSync(file('docs/refunds.md'), 'utf8')).not.toContain('guess');

  await on('debt.fragile.guess', 'undo').click();
  await page_(page).getByTestId('langit-map-approve-all').click();
  await expect(said).toHaveText('All 6 tags are saved');
  expect(await tree()).toMatchObject({ 'debt.fragile.guess': 'stated 1' });
});

test('a map that cannot be shown opens nothing', () => {
  const leaf = { description: 'x', items: ['docs/refunds.md'] };
  const wrong = ctl('show', { subject: 'x', tags: [{ ...leaf, name: 'system.mine' }] });
  expect(wrong.problems.join()).toContain('system.mine');
  expect(wrong.page).toBeFalsy();
  const lost = ctl('show', { subject: 'x', tags: [{ name: 'lost', description: 'x', items: ['gone.md'] }] });
  expect(lost.problems.join()).toContain('gone.md');
  expect(lost.page).toBeFalsy();
});

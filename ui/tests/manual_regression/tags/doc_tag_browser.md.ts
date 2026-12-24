/** From a statements block to its tag and back — see doc_tag_browser.md. */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';

import { activeProject, createProjectMarkdown, deleteMarkdown, type SeededMarkdown } from '../editor/_seed';
import { apiBase } from '../_shared/api';

const byId = (page: Page, id: string) => page.getByTestId(id);
const statementsIcon = (page: Page, area: string) => byId(page, area).locator('.fp-icon[style*="statements.svg"]');
const block = (tag: string, ...basis: string[]) =>
  [
    '```statements',
    `tag: ${tag}`,
    'statements:',
    ...basis.map((b) => `  - text: A rule.\n    basis: ${b}`),
    '```',
  ].join('\n');
const LONG = Array.from({ length: 60 }, (_, i) => `Paragraph ${i + 1}.`).join('\n\n');

const seeded: SeededMarkdown[] = [];

/** Write a document under the header its create made (it carries the id), and index what was written. */
async function seed(request: APIRequestContext, name: string, body: string): Promise<SeededMarkdown> {
  const doc = await createProjectMarkdown(request, name);
  seeded.push(doc);
  const [header] = readFileSync(doc.assetRef, 'utf8').match(/^---\n[\s\S]*?\n---\n/) ?? [''];
  writeFileSync(doc.assetRef, `${header}\n${body}\n`, 'utf8');
  const { id: project } = await activeProject(request);
  const indexed = await request.post(
    `${apiBase()}/api/v1/graph/compute_node/@local/fs-records/index?type=markdown&user=false&projects=${project}`,
  );
  expect(indexed.ok()).toBe(true);
  return doc;
}

async function open(page: Page, doc: SeededMarkdown, mode: 'view' | 'editor') {
  await page.goto(`/dock/assets/editor/markdown/typeid/markdown-${doc.id}`);
  const chip = byId(page, `editor-mode-chip-${mode}`);
  await expect(chip).toBeEnabled({ timeout: 20_000 });
  await expect(page.locator('.milkdown h1')).toBeVisible();
  await expect(async () => {
    if ((await chip.getAttribute('data-mode-active')) !== 'true') await chip.click();
    await expect(chip).toHaveAttribute('data-mode-active', 'true', { timeout: 500 });
  }).toPass();
}

const scrolled = (page: Page) => page.locator('.milkdown').evaluate((el) => Math.round(el.scrollTop));

test.afterEach(async ({ request }) => {
  for (const doc of seeded.splice(0)) {
    rmSync(doc.assetRef, { force: true });
    await deleteMarkdown(request, doc.id);
  }
});

test('from a block to its tag, and back to a block', async ({ page, request }) => {
  const root = `qa_tags_${Date.now()}`;
  const first = await seed(
    request,
    `${root}-first`,
    `# First rules\n\n${block(`${root}.shape`, 'stated', 'proposed')}`,
  );
  await seed(
    request,
    `${root}-second`,
    `# Second rules\n\n${LONG}\n\n## Naming\n\n${block(`${root}.names.kinds`, 'stated')}\n\n${LONG}\n\n${block(`${root}.names.files`, 'stated')}\n\n${LONG}`,
  );
  const rows = page.locator('.tb-item');

  await open(page, first, 'view');
  await expect(byId(page, 'fence-render-retag')).toHaveCount(0);
  await byId(page, 'fence-render-tag').click();
  await expect(page).toHaveURL(new RegExp(`/dock/tag/browse/${root}\\.shape\\?.*type=statement_doc`));
  await expect(rows).toHaveText([/First rules.*2 statements · 1 stated, 1 proposed/s]);

  await page.locator(`.tag-browser nav button[title="${root}"]`).click();
  await expect(page).toHaveURL(/type=statement_doc/);
  await expect(rows).toHaveCount(2);
  await expect(rows.filter({ hasText: 'First rules' })).toHaveCount(1);
  await expect(rows.filter({ hasText: 'Second rules' })).toContainText('2 statements · stated');
  await page
    .getByRole('group', { name: 'Filter by link type' })
    .getByRole('button', { name: 'All', exact: true })
    .click();
  await expect(page).not.toHaveURL(/type=/);

  await rows.filter({ hasText: 'Second rules' }).click();
  const landed = page.locator(`[data-block-tag="${root}.names.kinds"]`);
  await expect(landed).toHaveClass(/flowpad-comment-flash/);
  await expect(page).not.toHaveURL(/[?&]at=/);
  const fromTop = async () => (await landed.boundingBox())!.y - (await page.locator('.milkdown').boundingBox())!.y;
  await expect.poll(fromTop).toBeCloseTo(64, -1);

  await page.locator(`[data-block-tag="${root}.names.files"]`).hover(); // scrolls to it
  await page.mouse.wheel(0, 120);
  await expect.poll(() => scrolled(page)).toBeGreaterThan(1000);
  await page.waitForTimeout(300); // the wheel glides to its end
  const left = await scrolled(page);
  await page.locator(`[data-block-tag="${root}.names.files"]`).getByTestId('fence-render-tag').click();
  await expect(rows).toHaveCount(1);
  await byId(page, 'top-nav-back').click();
  await expect(landed).toBeAttached();
  await expect.poll(() => scrolled(page)).toBe(left);
});

test('the pencil changes the tag', async ({ page, request }) => {
  const root = `qa_tags_${Date.now()}`;
  await seed(request, `${root}-other`, `# Other\n\n${block(`${root}.after`, 'stated')}`);
  const doc = await seed(request, `${root}-doc`, `# Rules\n\n${block(`${root}.before`, 'stated')}`);
  await open(page, doc, 'editor');

  const pencil = byId(page, 'fence-render-retag');
  const menu = byId(page, 'tag-selector');
  await pencil.click();
  await expect(menu).toBeVisible();
  await pencil.click();
  await expect(menu).toHaveCount(0);

  await pencil.click();
  await byId(page, `tag-selector-option-${root}.after`).click();
  await expect(page.locator(`[data-block-tag="${root}.after"]`)).toBeVisible();
  // At once, before the change is saved: the browser already knows it.
  await byId(page, 'fence-render-tag').click();
  await expect(page.locator('.tb-item')).toHaveCount(2);
  await expect(page.locator('.tb-item', { hasText: 'Rules' })).toBeVisible();
  expect(readFileSync(doc.assetRef, 'utf8')).toContain(`tag: ${root}.after`);

  // And the open browser follows a change made outside it.
  writeFileSync(doc.assetRef, readFileSync(doc.assetRef, 'utf8').replaceAll(`${root}.after`, `${root}.later`), 'utf8');
  await byId(page, 'top-nav-back').click();
  await page.locator(`[data-block-tag="${root}.later"]`).getByTestId('fence-render-tag').click();
  await expect(page.locator('.tb-item')).toHaveText([/Rules/]);
});

test('a plain document becomes Statements when its first block is written', async ({ page, request }) => {
  const root = `qa_tags_${Date.now()}`;
  const doc = await seed(request, `${root}-plain`, '# Plain\n\nNo rules yet.');
  await open(page, doc, 'editor');
  await expect(byId(page, 'top-nav-address')).toBeVisible();
  await expect(statementsIcon(page, 'top-nav-address')).toHaveCount(0);

  await page.getByText('No rules yet.').click();
  await page.keyboard.press('End');
  await page.keyboard.press('Enter');
  await page.keyboard.type('```statements ');
  for (const line of [`tag: ${root}.first`, 'statements:', '  - text: The first rule.']) {
    await page.keyboard.type(line);
    await page.keyboard.press('Enter');
  }
  await expect(statementsIcon(page, 'top-nav-address')).toBeVisible({ timeout: 10_000 });
  await expect(statementsIcon(page, 'terminal-tabs-row').first()).toBeVisible();
});

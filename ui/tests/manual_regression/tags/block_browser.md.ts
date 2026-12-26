/** What a block depends on and what uses it — see block_browser.md. */
import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

import { block, byId, deleteSeeded, open, seed } from './_docs';

test.afterEach(({ request }) => deleteSeeded(request));

test('from a block to the ones around it, to the tags, and back to its document', async ({ page, request }) => {
  const root = `qa_blocks_${Date.now()}`;
  await seed(request, `${root}-base`, `# Base rules\n\n${block(`${root}.truth`, ['stated', 'proposed'])}`);
  const filler = Array.from({ length: 40 }, (_, i) => `Paragraph ${i + 1}.`).join('\n\n');
  const doc = await seed(
    request,
    `${root}-doc`,
    `# Asset rules\n\n${filler}\n\n${block(`${root}.assets`, ['stated'], [`${root}.truth`])}\n\n${filler}\n\n${block(`${root}.scope`, ['proven'], [`${root}.assets`])}`,
  );
  const assets = page.locator(`[data-block-tag="${root}.assets"]`);
  const side = (name: string) => page.getByRole('region', { name }).locator('.tb-row');

  await open(page, doc, 'view');
  await expect(assets.getByTestId('lw-depends-on')).toHaveText(['truth']);
  await expect(assets.getByTestId('lw-used-by')).toHaveText(['scope']);
  await expect(assets.getByTestId('lw-link-add')).toHaveCount(0);

  await assets.getByTestId('lw-depends-on').click();
  await expect(page).toHaveURL(new RegExp(`/dock/tag/blocks/${root}\\.truth`));
  await expect(byId(page, 'top-nav-address')).toContainText('Statements');
  await expect(side('Depends on')).toHaveCount(0);
  await expect(side('Used by')).toHaveText([/Assets.*1 statement · stated/s]);

  await side('Used by').click();
  await expect(side('Depends on')).toHaveText([/Truth.*2 statements · 1 stated, 1 proposed/s]);
  await expect(side('Used by')).toHaveText([/Scope/]);
  await expect(page.locator('.tb-curves path')).toHaveCount(2);

  await byId(page, 'tb-switch-tags').click();
  await expect(page).toHaveURL(new RegExp(`/dock/tag/browse/${root}\\.assets\\?.*type=statement_doc`));
  await expect(page.locator('.tb-item')).toHaveText([/Asset rules/]);
  await byId(page, 'tb-switch-blocks').click();
  await expect(page).toHaveURL(new RegExp(`/dock/tag/blocks/${root}\\.assets`));

  await byId(page, 'block-browser-open').click();
  await expect(assets).toHaveClass(/flowpad-comment-flash/);
  const fromTop = async () => (await assets.boundingBox())!.y - (await page.locator('.milkdown').boundingBox())!.y;
  await expect.poll(fromTop).toBeCloseTo(64, -1);
  await byId(page, 'top-nav-back').click();
  await expect(side('Used by')).toHaveText([/Scope/]);

  // Up: the blocks under the tag, starting from the ones that depend on nothing there.
  await page.locator(`.tag-browser nav button[title="${root}"]`).click();
  await expect(side('Base statements')).toHaveText([/Truth/]);
  await expect(side('Used by')).toHaveText([/Assets/]);
  await expect(page.locator('.tb-counts')).toContainText('4 statements');
});

test('links are added, taken off and repaired on the block', async ({ page, request }) => {
  const root = `qa_blocks_${Date.now()}`;
  const base = await seed(request, `${root}-base`, `# Base rules\n\n${block(`${root}.truth`, ['stated'])}`);
  const doc = await seed(
    request,
    `${root}-doc`,
    `# Asset rules\n\n${block(`${root}.assets`, ['stated'], [`${root}.truth`])}\n\n${block(`${root}.records`, ['stated'])}\n\n${block(`${root}.scope`, ['stated'], [`${root}.assets`])}`,
  );
  const at = (name: string) => page.locator(`[data-block-tag="${root}.${name}"]`);
  const option = (name: string) => byId(page, `block-selector-option-${root}.${name}`);
  const written = () => readFileSync(doc.assetRef, 'utf8');
  await open(page, doc, 'editor');

  await at('assets').getByTestId('lw-link-add').click();
  await expect(option('scope')).toContainText('uses this');
  await expect(option('scope')).toHaveAttribute('aria-disabled', 'true');
  await expect(option('truth')).toHaveAttribute('aria-disabled', 'true');
  await option('records').click();
  await expect(at('assets').getByTestId('lw-depends-on')).toHaveText(['truth', 'records']);
  await expect(at('records').getByTestId('lw-used-by')).toHaveText(['assets']); // once it is saved
  expect(written()).toContain(`depends_on:\n  - ${root}.truth\n  - ${root}.records\nstatements:`);

  await at('assets').getByTestId('lw-depends-on').nth(1).hover();
  await at('assets').getByTestId(`lw-link-off-${root}.records`).click();
  await expect(at('assets').getByTestId('lw-depends-on')).toHaveText(['truth']);
  await expect(at('records').getByTestId('lw-used-by')).toHaveCount(0);

  // The other block gets another tag, in another window: the link says so, and a click finds the block again.
  const other = await page.context().newPage();
  await open(other, base, 'editor');
  await byId(other, 'fence-render-tag').hover();
  await byId(other, 'fence-render-retag').click();
  await byId(other, 'quick-tag-field').fill(`${root}.facts`);
  await other.keyboard.press('Enter');
  await expect(other.locator(`[data-block-tag="${root}.facts"]`)).toBeVisible();
  const missing = at('assets').getByTestId('lw-depends-on');
  await expect(missing).toHaveText(['truth · not found']);
  await missing.click();
  await option('facts').click();
  await expect(missing).toHaveText(['facts']);
  await expect.poll(() => written()).toContain(`depends_on:\n  - ${root}.facts\nstatements:`);
});

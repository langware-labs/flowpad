/** From a statements block to its tag and back — see doc_tag_browser.md. */
import { expect, test, type Page } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';

import { apiBase } from '../_shared/api';
import { block, byId, deleteSeeded, open, seed } from './_docs';

const statementsIcon = (page: Page, area: string) => byId(page, area).locator('.fp-icon[style*="statements.svg"]');
const LONG = Array.from({ length: 60 }, (_, i) => `Paragraph ${i + 1}.`).join('\n\n');

const scrolled = (page: Page) => page.locator('.milkdown').evaluate((el) => Math.round(el.scrollTop));

test.afterEach(({ request }) => deleteSeeded(request));

test('changing theme repaints map text without resetting zoom', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('theme', 'dark'));
  await page.goto('/dock/tag/browse?view=map');
  const canvas = byId(page, 'tag-map-canvas');
  await byId(page, 'tag-map-zoom-in').click();
  const zoom = page.locator('.tb-zoom output');
  await expect(zoom).toHaveText('125%');
  for (const theme of ['light', 'dark']) {
    await page.getByRole('button', { name: 'Toggle theme' }).click();
    await expect(page.locator('html')).toHaveClass(new RegExp(theme));
    // Check painted pixels. CSS changes alone leave the old bitmap in place.
    await expect
      .poll(() =>
        canvas.evaluate((el: HTMLCanvasElement) => {
          const [r, g, b] = getComputedStyle(el).color.match(/\d+/g)!.map(Number);
          const { data } = el.getContext('2d')!.getImageData(0, 0, el.width, el.height);
          for (let i = 0; i < data.length; i += 4) {
            if (data[i] === r && data[i + 1] === g && data[i + 2] === b && data[i + 3] === 255) return true;
          }
          return false;
        }),
      )
      .toBe(true);
    await expect(zoom).toHaveText('125%');
  }
});

test('Tags and Map share the projection, exact tag and search', async ({ page, request }) => {
  const root = `qa_map_${Date.now()}`;
  const target = `${root}.right.shape`;
  await seed(
    request,
    root,
    `# Map rules\n\n${block(`${root}.left.shape`, ['stated'])}\n\n${block(target, ['proven'])}`,
  );
  await page.goto(`/dock/tag/browse/${root}.left.shape?type=statement_doc&sort=name`);
  await expect(page.locator('.tb-item')).toContainText('Map rules');
  const projections: string[] = [];
  page.on('request', (req) => {
    if (new URL(req.url()).pathname === '/api/v1/subgraph/tag') projections.push(req.url());
  });
  await byId(page, 'tb-switch-map').click();
  await expect(byId(page, 'tag-map-canvas')).toBeVisible();
  await expect(page).toHaveURL(/view=map/);
  await byId(page, 'tag-map-fit').click();
  await expect(page).toHaveURL(/\/tag\/browse\?.*view=map/);
  await byId(page, 'tag-map-zoom-in').click();
  await expect(page.locator('.tb-zoom output')).toHaveText('125%');
  await page.keyboard.press('Escape');
  await expect(page.locator('.tb-zoom output')).toHaveText('100%');
  const search = page.locator('.tag-browser .tb-search input');
  await search.fill(target);
  await page.getByRole('option', { name: target, exact: true }).click();
  await expect(page).toHaveURL((url) => url.pathname.endsWith('/' + target) && url.searchParams.get('view') === 'map');
  await byId(page, 'tb-switch-tags').click();
  await expect(page.locator('.tb-item')).toContainText('1 statement · proven');
  // A fresh Map visit centres the tag. Pan it away from centre, then follow it.
  const canvas = byId(page, 'tag-map-canvas');
  await byId(page, 'tb-switch-map').click();
  await byId(page, 'tag-map-zoom-in').click();
  await canvas.press('ArrowDown');
  const zoom = page.locator('.tb-zoom output');
  const before = await zoom.innerText();
  const position = await canvas.evaluate((el) => ({ x: el.clientWidth / 2, y: el.clientHeight / 2 - 60 }));
  await canvas.click({ position });
  await expect(page.locator('.tb-item')).toContainText('1 statement · proven');
  await expect(search).toHaveValue(target);
  const url = new URL(page.url());
  expect(url.searchParams.has('view')).toBe(false);
  expect(url.searchParams.get('type')).toBe('statement_doc');
  expect(url.searchParams.get('sort')).toBe('name');
  await byId(page, 'top-nav-back').click();
  await expect(zoom).toHaveText(before);
  await canvas.hover({ position });
  await expect(page.locator('.tb-canvas [role=tooltip]')).toContainText(target);
  await page.goBack();
  await expect(page.locator('.tb-item')).toContainText('1 statement · proven');
  await page.goForward();
  await expect(zoom).toHaveText(before);
  await canvas.hover({ position });
  await expect(page.locator('.tb-canvas [role=tooltip]')).toContainText(target);
  await byId(page, 'tb-switch-tags').click();
  await byId(page, 'tb-switch-map').click();
  await canvas.hover();
  await expect(page.locator('.tb-canvas [role=tooltip]')).toContainText(target);
  expect(projections).toEqual([]);
});

test('edit a derived tag, then update the same tag from its hover card', async ({ page, request }) => {
  const name = `qa_card_${Date.now()}`;
  await seed(request, name, block(name, ['stated']));
  await page.goto(`/dock/tag/browse/${name}`);
  const card = page.locator('.tag-card');
  const button = (name: string) => card.getByRole('button', { name, exact: true });
  await button('Edit').click();
  await card.getByLabel('Title').fill('Engineering');
  await button('Color').click();
  await page.getByRole('option', { name: 'teal' }).click();
  await page.keyboard.press('Escape');
  await button('Icon').click();
  await page.getByRole('option', { name: 'Star', exact: true }).click();
  await page.keyboard.press('Escape');
  const created = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/graph/tag/edit'));
  await button('Save').click();
  const { data } = await (await created).json();
  try {
    await expect(card.locator('h2')).toHaveText('Engineering');
    await byId(page, 'tb-switch-map').click();
    await byId(page, 'tag-map-canvas').hover();
    await expect(card).toBeHidden();
    await expect(card.locator('code')).toHaveText(name);
    await button('Edit').click();
    await card.getByLabel('Description').fill('Build and test');
    await button('Save').click();
    await byId(page, 'tb-switch-tags').click();
    await expect(card).toContainText('Build and test');
    await page.reload();
    await expect(card).toContainText('Build and test');
    await expect(card.locator('.tag-mark')).toHaveCSS('color', 'rgb(13, 148, 136)');
    await expect(card.locator('.lucide-tag')).toBeVisible();
    await expect(card.locator('.lucide-star')).toBeVisible();
  } finally {
    await request.delete(`${apiBase()}/api/v1/graph/tag/${data.id}`);
  }
});

test('from a block to its tag, and back to a block', async ({ page, request }) => {
  const root = `qa_tags_${Date.now()}`;
  const first = await seed(
    request,
    `${root}-first`,
    `# First rules\n\n${block(`${root}.shape`, ['stated', 'proposed'])}`,
  );
  await seed(
    request,
    `${root}-second`,
    `# Second rules\n\n${LONG}\n\n## Naming\n\n${block(`${root}.names.kinds`, ['stated'])}\n\n${LONG}\n\n${block(`${root}.names.files`, ['stated'])}\n\n${LONG}`,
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
  await seed(request, `${root}-other`, `# Other\n\n${block(`${root}.after`, ['stated'])}`);
  const doc = await seed(request, `${root}-doc`, `# Rules\n\n${block(`${root}.before`, ['stated'])}`);
  await open(page, doc, 'editor');

  const pencil = byId(page, 'fence-render-retag');
  const menu = byId(page, 'quick-tag-menu');
  await byId(page, 'fence-render-tag').hover();
  await pencil.click();
  await expect(menu).toBeVisible();
  await pencil.click();
  await expect(menu).toHaveCount(0);

  await pencil.click();
  await byId(page, `quick-tag-tag-${root}.after`).click();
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

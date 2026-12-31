/**
 * Pointing at the "needs you" list never moves a line of it, and a press on the way past opens the thing, never runs an
 * answer (`docs/needs-you.md`). Only a real browser tells: jsdom has no layout, so every line is at 0 there.
 */
import { expect, test, type Page } from '@playwright/test';
import postcss from 'postcss';
import tailwind from 'tailwindcss';
import loadConfig from 'tailwindcss/loadConfig.js';
import { bundle, file } from './bundle';

/** The production list, with items as wide as they get. `did` is what was pressed. */
const HOST = `
import { createElement as h } from 'react';
import { createRoot } from 'react-dom/client';
import { NeedsYouList } from '@src/components/needs-you/NeedsYouList';
window.did = [];
const did = (what) => () => { window.did.push(what); return Promise.resolve(); };
const items = ['a', 'b', 'c', 'd'].map((key) => ({
  key, mark: null, projectId: 'p', name: 'Guide skill context-gathering pattern ' + key, line: 'Search fails on apostrophes', when: '1h ago',
  open: did('open ' + key), reply: did('reply ' + key), later: did('later ' + key), dismiss: did('dismiss ' + key),
  answers: ['Fix search errors', 'Find missing notes', 'Measure search speed', 'Ask'].map((label) => ({ label, run: did('answer ' + key) })),
  // The last one's answer did not go through: its chip is there before it is pointed at.
  ...(key === 'd' ? { problem: { words: 'Yes not sent', error: { key: 'd', title: 'Yes not sent', tone: 'red', dismissed: false } } } : {}),
}));
createRoot(document.getElementById('root')).render(
  h(NeedsYouList, { kind: 'chats', icon: null, items, onLeave() {}, onExpand() {} }));`;

const STUBS = {
  // What an error is and does brings the whole app in; its chip is the real one.
  '@src/components/errors/ErrorsProvider': `export const useErrors = () => ({ errors: [], tell() {} });`,
  '@src/components/errors/errors-of': `export const triedError = () => ({});`,
  '@src/components/errors/app-error': `export const errorAt = () => null; export const placeOf = { tried: () => '' };`,
  '@src/components/errors/ErrorCard': `export const ErrorCard = () => null;`,
  './ErrorCard': `export const ErrorCard = () => null;`,
  '@src/notifications/error-details-store': `export const useDetailsShown = () => false; export const detailsShown = () => false;`,
  '@src/components/project/ProjectIconChip': `import { createElement as h } from 'react';
    export const ProjectIconChip = () => h('span', { style: { flex: 'none', width: 100 } }, 'flowpad-oss');`,
  '@lingui/react/macro': `export const useLingui = () => ({ i18n: { locale: 'en-US' },
    t: (words, ...values) => String.raw({ raw: words }, ...values) });`,
};

let host: string;
let css: string;
test.beforeAll(async () => {
  [host, css] = await Promise.all([
    bundle(HOST, STUBS),
    postcss([tailwind({ ...loadConfig(file('../../tailwind.config.ts')), content: [file('../../src/components/{needs-you,errors,ui}/*.tsx')] })])
      .process('@tailwind base; @tailwind components; @tailwind utilities;', { from: undefined })
      .then((made) => made.css),
  ]);
});
test.beforeEach(async ({ page }) => {
  await page.setContent(`<!doctype html><style>${css}</style><div id="root"></div>`);
  await page.addScriptTag({ content: `(() => {${host}})()` });
  await row(page, 'a').waitFor();
});

const row = (page: Page, key: string) => page.locator(`[data-testid="needs-you-item"][data-key="${key}"]`);
const did = (page: Page) => page.evaluate(() => (window as unknown as { did: string[] }).did);
/** Where every line is, and how tall the list is. */
const lines = (page: Page) =>
  page.getByTestId('needs-you-menu').evaluate((menu) => [
    menu.getBoundingClientRect().height,
    ...[...menu.querySelectorAll('[data-testid="needs-you-item"]')].map((el) => el.getBoundingClientRect().top),
  ]);
/** Moves onto an item, at `x` along it. */
const moveTo = async (page: Page, key: string, x = 220) => {
  const box = (await row(page, key).boundingBox())!;
  await page.mouse.move(box.x + x, box.y + box.height / 2, { steps: 5 });
};

test('no line moves, down the list and back up, nor when an item is answered in', async ({ page }) => {
  const still = await lines(page);
  for (const key of ['a', 'b', 'c', 'd', 'c', 'b', 'a']) {
    await moveTo(page, key);
    await expect(row(page, key).getByTestId('needs-you-toolbar')).toBeVisible();
    expect(await lines(page), `on ${key}`).toEqual(still);
  }
  for (const opens of ['needs-you-more', 'needs-you-reply', 'needs-you-later']) {
    await row(page, 'a').getByTestId(opens).click();
    await expect(page.getByTestId('needs-you-back')).toBeVisible();
    expect(await lines(page), opens).toEqual(still);
    await page.getByTestId('needs-you-back').click();
  }
});

test('the name stays beside the widest answers, and nothing sticks out of the list', async ({ page }) => {
  await moveTo(page, 'b');
  const toolbar = (await row(page, 'b').getByTestId('needs-you-toolbar').boundingBox())!;
  const name = (await row(page, 'b').getByTestId('needs-you-open').boundingBox())!;
  const menu = (await page.getByTestId('needs-you-menu').boundingBox())!;
  expect(name.width).toBeGreaterThan(200);
  expect(name.x + name.width).toBeLessThanOrEqual(toolbar.x);
  expect(toolbar.x + toolbar.width).toBeLessThanOrEqual(menu.x + menu.width);
});

test('a press begun before the answers show opens the thing, even when they show under it', async ({ page }) => {
  await moveTo(page, 'c', 600);
  await page.mouse.down();
  await expect(row(page, 'c').getByTestId('needs-you-toolbar')).toBeVisible();
  await page.mouse.up();
  expect(await did(page)).toEqual(['open c']);
});

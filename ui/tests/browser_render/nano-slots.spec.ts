/**
 * A slot always shows its widget, however the file is written. Only a real browser tells: a `<template>` before any
 * `<body>` is parsed into the page's head, where nothing is ever drawn.
 */
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import { expect, test, type Page } from '@playwright/test';
import { build, type Rollup } from 'vite';
import { nanoGuestPlugin } from '../../nano-guest-plugin';

const file = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const SKILL = '../../../flow_sdk/system_projects/flowpad_assistant/.claude/skills/flow-js/reference/api.md';

/** The production frame, alone on a page: `mount(source, slot, fit)`. */
const HOST = `
import { createElement as h } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { NanoFrame } from '@src/components/nano-app/NanoFrame';
window.asked = [];
window.mount = (source, slot, fit) => flushSync(() => createRoot(document.getElementById('root')).render(
  h('div', { style: { height: 300 } }, h(NanoFrame, { source, slot, fit, title: 'app', testId: 'app',
    onOpen: (name) => window.asked.push(name), onError: (why) => window.asked.push('error: ' + why) }))));`;
/** What an app of this computer runs on, without the backend its SDK reads from. */
const OWN_SDK = `
import { mountSlot, nanoApp } from '@sdk/apps/nano-core';
const start = async () => nanoApp({ slot: mountSlot(new URLSearchParams(location.search).get('slot')), input: null, saved: null, save: async () => {} });
export const nano = { start };`;
const ENTRY = file('../../src/browser-render-host.js');
const bundle = async (source: string) => {
  const built = (await build({
    configFile: false,
    publicDir: false,
    logLevel: 'error',
    define: { 'process.env.NODE_ENV': '"production"' },
    plugins: [
      nanoGuestPlugin(),
      { name: 'host', enforce: 'pre', resolveId: (id) => (id === ENTRY ? id : null), load: (id) => (id === ENTRY ? source : null) },
    ],
    resolve: { alias: { '@src': file('../../src'), '@sdk': file('../../../ts_sdk/src') } },
    build: { write: false, minify: false, lib: { entry: ENTRY, formats: ['es'], fileName: 'host' } },
  })) as Rollup.RollupOutput[];
  return built[0].output[0].code;
};

let host: string;
let ownSdk: string;
/** The file an app of this computer is served from. */
let served = '';
test.beforeAll(async () => {
  host = `(() => {${await bundle(HOST)}})()`;
  ownSdk = await bundle(OWN_SDK);
});
test.beforeEach(async ({ page }) => {
  const answers: Record<string, () => { contentType: string; body: string }> = {
    '/': () => ({ contentType: 'text/html', body: '<!doctype html><style>.h-full{height:100%}iframe{display:block;width:100%;border:0}</style><div id="root"></div>' }),
    '/app.html': () => ({ contentType: 'text/html; charset=utf-8', body: served }),
    '/sdk/flowpad-sdk.js': () => ({ contentType: 'text/javascript', body: ownSdk }),
  };
  await page.route('http://flowpad.test/**', (route) => route.fulfill(answers[new URL(route.request().url()).pathname]()));
});

type Slot = string | string[];
type Fit = 'content' | 'fill';
const appOf = (page: Page, own: boolean) => {
  const frame = page.frameLocator('[data-testid="app"]');
  return own ? frame : frame.frameLocator('iframe');
};
/** Shows `html` in `slot`: the text the person sees, none of it cut, and how tall the frame is. */
async function shown(page: Page, html: string, slot: Slot, fit: Fit, own = false) {
  await page.goto('http://flowpad.test/');
  await page.addScriptTag({ content: host });
  served = html;
  const source = own ? { mode: 'own', src: `/app.html?slot=${String(slot)}` } : { mode: 'locked', html };
  await page.evaluate((args) => (window as unknown as { mount: (...a: unknown[]) => void }).mount(...args), [source, slot, fit]);
  const app = appOf(page, own).locator('html[data-slot]');
  await app.waitFor({ state: 'attached' });
  const frame = page.getByTestId('app');
  const below = () => app.evaluate(() => {
    const ends = [...document.querySelectorAll('p, h1, button')].map((el) => el.getBoundingClientRect().bottom);
    return Math.max(...ends) - window.innerHeight;
  });
  await expect.poll(below, { message: `${String(slot)} is cut` }).toBeLessThanOrEqual(0);
  return { text: (await app.evaluate(() => document.body.innerText)).trim(), height: (await frame.boundingBox())!.height };
}

const MANIFEST = '<script type="application/json" id="nano-app">{"name": "review", "title": "Review"}</script>';
const START = `<script type="module">import { nano } from '/sdk/flowpad-sdk.js'; await nano.start();</script>`;
const HEADER = '<template data-slot="header">{{summary}}</template>';
const widget = (name: string, words = name) => `<template data-slot="${name}"><p>${words}</p></template>`;
const PAGE = '<main data-slot="page"><p>page</p></main>';
const SMALL = widget('block') + widget('panel');

const FILES: Record<string, string> = {
  'no html, head or body': MANIFEST + HEADER + SMALL + PAGE + START,
  'a doctype and nothing else': '<!doctype html>' + MANIFEST + HEADER + SMALL + PAGE + START,
  'a whole document': `<!doctype html><html><head>${MANIFEST}</head><body>${HEADER}${SMALL}${PAGE}${START}</body></html>`,
  'the page first': MANIFEST + PAGE + SMALL + HEADER + START,
};
/** The places Flowpad has, and the widget each takes when the file has them all. */
const PLACES: [Slot, Fit, string][] = [
  ['block', 'content', 'block'],
  [['notification', 'block'], 'content', 'block'],
  ['panel', 'fill', 'panel'],
  ['page', 'fill', 'page'],
];

for (const [how, html] of Object.entries(FILES))
  for (const own of [false, true])
    test(`${own ? 'own' : 'locked'}, ${how}: every slot shows its own widget, whole, and no other`, async ({ page }) => {
      for (const [slot, fit, expected] of PLACES) {
        const { text, height } = await shown(page, html, slot, fit, own);
        expect(text, String(slot)).toBe(expected);
        expect(height, String(slot)).toBeGreaterThan(30); // a line and the paragraph's margins
      }
    });

test('a widget made for one place is taken there before a general one', async ({ page }) => {
  const html = MANIFEST + widget('notification', 'short') + SMALL + PAGE + START;
  expect((await shown(page, html, ['notification', 'block'], 'content')).text).toBe('short');
  expect((await shown(page, html, 'block', 'content')).text).toBe('block');
});

test('a file with only a page is that page everywhere, however tall it says it is', async ({ page }) => {
  const pages = {
    plain: PAGE,
    'as tall as its window': '<style>body{margin:0}</style><main data-slot="page" style="height:100vh"><h1 style="margin:0">page</h1></main>',
    'all the way down': '<style>html,body{height:100%;margin:0}</style>' + PAGE,
    'in a template': widget('page'),
  };
  for (const [name, markup] of Object.entries(pages))
    for (const [slot, fit] of PLACES) {
      const { text, height } = await shown(page, MANIFEST + markup + START, slot, fit);
      expect(text, `${name} in ${String(slot)}`).toBe('page');
      if (fit === 'content') expect(height, `${name} in ${String(slot)}`).toBeLessThan(100);
    }
});

test('a frame follows its app both ways, also with no doctype or a page that fills it', async ({ page }) => {
  const line = '<p style="margin:0;font:16px/20px sans-serif">שלום לכולם</p>';
  for (const [name, own, before] of [
    ['locked', true, '<!doctype html>'],
    ['no doctype', true, ''],
    ['height 100%', true, '<!doctype html><style>html,body{height:100%}</style>'],
    ['locked', false, ''],
  ] as const) {
    const html = `${before}<style>body{margin:0}</style>${MANIFEST}<template data-slot="block"><div id="rows">${line.repeat(3)}</div></template>${PAGE}${START}`;
    const { text, height } = await shown(page, html, 'block', 'content', own);
    expect(text.split(/\n+/), name).toEqual(['שלום לכולם', 'שלום לכולם', 'שלום לכולם']);
    expect(height, name).toBe(60);
    const rows = appOf(page, own).locator('#rows');
    const tall = async () => (await page.getByTestId('app').boundingBox())!.height;
    for (const count of [9, 1]) {
      await rows.evaluate((el, count) => el.replaceChildren(...Array.from({ length: count }, () => el.children[0].cloneNode(true))), count);
      await expect.poll(tall, { message: `${name}, ${count} lines` }).toBe(count * 20);
    }
  }
});

test('the example in the flow-js skill works as it is written', async ({ page }) => {
  const example = (await readFile(file(SKILL), 'utf8')).split('## Nano-app')[1].match(/```html\n([\s\S]*?)```/)![1];
  for (const own of [false, true])
    for (const [slot, fit, expected] of PLACES) {
      expect((await shown(page, example, slot, fit, own)).text.toLowerCase(), String(slot)).toContain(`the ${expected}`);
      expect(await page.evaluate(() => (window as unknown as { asked: string[] }).asked)).toEqual([]);
    }
});

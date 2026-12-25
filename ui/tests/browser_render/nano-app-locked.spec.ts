import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import { expect, test, type FrameLocator, type Page } from '@playwright/test';
import { build, type Rollup } from 'vite';
import { nanoGuestPlugin } from '../../nano-guest-plugin';

const file = (path: string) => fileURLToPath(new URL(path, import.meta.url));

/** The production frame inside the production drawer: `mount(html)`, `drawer(open)`, `said` (what the app put out). */
const HOST = `
import { createElement as h, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { NanoFrame } from '@src/components/nano-app/NanoFrame';
import { TabbedSideDrawer } from '@src/components/ui/side-drawer';
const said = [];
let setOpen;
function Host({ html }) {
  const [open, set] = useState(true);
  setOpen = set;
  const app = h(NanoFrame, { source: { mode: 'locked', html }, slot: 'panel', title: 'app', testId: 'app',
    onOutput: (name, data) => said.push([name, data]), onError: (why) => said.push(['error', why]) });
  return h(TabbedSideDrawer, { open, onOpenChange: set, activeTab: 'app', onActiveTabChange() {},
    tabs: [{ id: 'app', label: 'App', icon: () => null }], keepMounted: ['app'], children: { app } });
}
window.host = {
  said,
  mount: (html) => flushSync(() => createRoot(document.getElementById('root')).render(h(Host, { html }))),
  drawer: (open) => flushSync(() => setOpen(open)),
};`;

/** Where HOST would be, had it been a file: its imports are found from there. */
const ENTRY = file('../../src/browser-render-host.js');

let host: string;
/** A server the app must not reach, and every address it was asked for. */
let outside: Server;
let asked: string[] = [];
let site: Server;
const origin = (server: Server) => `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
const listen = (server: Server) => new Promise<Server>((up) => server.listen(0, '127.0.0.1', () => up(server)));

test.beforeAll(async () => {
  const built = (await build({
    configFile: false,
    publicDir: false,
    logLevel: 'error',
    define: { 'process.env.NODE_ENV': '"production"' },
    plugins: [
      nanoGuestPlugin(),
      { name: 'host', enforce: 'pre', resolveId: (id) => (id === ENTRY ? id : null), load: (id) => (id === ENTRY ? HOST : null) },
    ],
    resolve: { alias: { '@src': file('../../src'), '@sdk': file('../../../ts_sdk/src') } },
    build: { write: false, minify: false, lib: { entry: ENTRY, formats: ['es'], fileName: 'host' } },
  })) as Rollup.RollupOutput[];
  host = `(() => {${built[0].output[0].code}})()`;
  outside = await listen(
    createServer((request, answer) => {
      asked.push(new URL(request.url!, 'http://x').pathname);
      answer.setHeader('access-control-allow-origin', '*');
      answer.end('x');
    }),
  );
  site = await listen(
    createServer((_, answer) => {
      answer.setHeader('content-type', 'text/html');
      answer.end('<!doctype html><style>.hidden{display:none}</style><div id="root"></div>');
    }),
  );
});
test.afterAll(() => [outside, site].forEach((server) => (server.close(), server.closeAllConnections())));
test.beforeEach(async ({ page }) => {
  asked = [];
  await page.goto(origin(site));
  await page.addScriptTag({ content: host });
});

type Host = { said: [string, unknown][]; mount: (html: string) => void; drawer: (open: boolean) => void };
const inPage = <A>(page: Page, run: (host: Host, arg: A) => unknown, arg: A) =>
  page.evaluate(`(${String(run)})(window.host, ${JSON.stringify(arg)})`);
const said = (page: Page) => page.evaluate(() => (window as unknown as { host: Host }).host.said);
const appOf = (page: Page): FrameLocator => page.frameLocator('[data-testid="app"]').frameLocator('iframe');
/** Every request already made has arrived once this one has: same server, asked for last. */
const settle = async (page: Page) => {
  await page.evaluate((url) => fetch(url).then((r) => r.text()), `${origin(outside)}/last`);
  return asked.filter((path) => path !== '/last');
};

/** Every way out a page has, each to its own address. */
const WAYS_OUT = (url: string) => `
const ways = {
  fetch: () => fetch('${url}/fetch'),
  beacon: () => navigator.sendBeacon('${url}/beacon', 'x'),
  image: () => new Promise((done) => { const i = new Image(); i.onload = i.onerror = done; i.src = '${url}/image'; }),
  style: () => { const s = document.createElement('style'); s.textContent = 'body{background:url(${url}/style)}'; document.head.append(s); },
  script: () => new Promise((done) => { const s = document.createElement('script'); s.onload = s.onerror = done; s.src = '${url}/script'; document.head.append(s); }),
  frame: () => { const f = document.createElement('iframe'); f.src = '${url}/frame'; document.body.append(f); },
  form: () => { const f = document.createElement('form'); f.action = '${url}/form'; f.target = '_self'; document.body.append(f); f.submit(); },
  popup: () => window.open('${url}/popup'),
};
for (const [way, go] of Object.entries(ways)) { try { await go(); } catch { /* refused */ } }`;

test('a locked app reaches no network, no storage and no page around it', async ({ page }) => {
  // Its first script stands before anything that looks like a head: the lock is closed by then all the same.
  const app = (after: string) => `<!doctype html><script>first = typeof RTCPeerConnection</script><header>app</header><script type="module">
    import { nano } from '/sdk/flowpad-sdk.js';
    const app = await nano.start();
    ${WAYS_OUT(origin(outside))}
    const refused = (read) => { try { read(); return false; } catch { return true; } };
    app.emit('tried', {
      storage: refused(() => localStorage.length), around: refused(() => parent.parent.document.title),
      peer: [first, typeof RTCPeerConnection], madeFrame: !refused(() => { document.body.innerHTML = '<ifr' + 'ame srcdoc="x"></ifr' + 'ame>'; }),
    });
    ${after}</script>`;
  await inPage(page, (host, html) => host.mount(html), app(`location.href = '${origin(outside)}/itself?secret';`));
  await expect.poll(() => said(page)).toEqual([['tried', { storage: true, around: true, peer: ['undefined', 'undefined'], madeFrame: false }]]);
  expect(await settle(page)).toEqual([]);
  expect(page.context().pages().length, 'no window of its own').toBe(1);
});

test('the same page unlocked does reach it, so the ways out are real', async ({ page }) => {
  await page.evaluate((html) => {
    const frame = document.createElement('iframe');
    frame.srcdoc = html;
    document.body.append(frame);
  }, `<!doctype html><body><script type="module">${WAYS_OUT(origin(outside))}</script>`);
  await expect.poll(() => [...new Set(asked)].sort()).toEqual(['/beacon', '/fetch', '/form', '/frame', '/image', '/popup', '/script', '/style']);
});

test('its panel keeps what the person did in it while the drawer is closed', async ({ page }) => {
  await inPage(page, (host, html) => host.mount(html), await readFile(file('../support/findings-app.html'), 'utf8'));
  const filter = appOf(page).getByLabel('Filter');
  await filter.fill('leak');
  await inPage(page, (host, open) => host.drawer(open), false);
  await expect(page.getByTestId('app')).toBeHidden();
  await inPage(page, (host, open) => host.drawer(open), true);
  await expect(filter).toHaveValue('leak');
});

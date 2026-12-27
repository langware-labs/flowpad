import { expect, test, type Page } from '@playwright/test';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import type { IBrowser } from '@sdk';
import { apiContext } from '../_shared/api';
import { flow } from '../_shared/control-plane';
import { adjusted } from '../../adjustableTimeout';

// The footer's browser menu: one row per browser profile, each in a typed state.
// Structural only (no LLM, starts no browser). Which browsers a machine has differs,
// so the rows are checked against what `browser-status` answers.

const STATE = ['setup_required', 'ready', 'connected', 'failing'];

const row = (page: Page, id: string, part = '') => page.locator(`[data-testid="browser-row-${id}${part}"]`);

async function status() {
  const api = await apiContext();
  const projects = (await (await api.get('/api/v1/graph/project')).json()).data;
  const { id: project, fs_storage_mount_path: folder } = (Array.isArray(projects) ? projects : projects.items)[0] as Record<string, string>;
  const read = async () =>
    (await (await api.get(`/api/v1/graph/project/${project}/browser-status`)).json()).data as {
      browsers: IBrowser[];
      selected: string;
      session: { browser: string; reason: string };
    };
  const post = (action: string, body: Record<string, unknown>) => api.post(`/api/v1/graph/project/${project}/${action}`, { data: body });
  return { read, post, api, folder };
}

/** Forget a name this test gave one of the person's browsers. The app has no way to: a name is
 *  what sets such a browser up. So the instance's own preferences file is edited. */
function unmap(id: string) {
  const file = path.join(os.homedir(), '.flow', 'instances', process.env.FLOW_INSTANCE || 'prod', 'preferences.json');
  const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
  delete saved['preferences.browser.names']?.[id];
  fs.writeFileSync(file, JSON.stringify(saved, null, 2));
}

async function openMenu(page: Page) {
  await page.addInitScript(() => localStorage.setItem('llm-setup-modal-seen', 'true'));
  await page.goto('/dock/home');
  await page.locator('[data-testid="footer-browser-chip"]').click({ timeout: adjusted(30_000) });
  await expect(page.locator('[data-testid="browser-picker"]')).toBeVisible();
}

test.describe('Footer browser menu', () => {
  test('one row per browser, each in a known state', async ({ page }) => {
    const { browsers, selected } = await (await status()).read();
    const shown = browsers.filter((b) => !b.hidden);
    await openMenu(page);
    await expect(page.locator('[data-testid="browser-picker"] [data-state][data-needs]')).toHaveCount(shown.length);
    for (const browser of shown) {
      const line = row(page, browser.id);
      expect(STATE).toContain(await line.getAttribute('data-state'));
      // One button, named by the backend: Set up, Install, Open, or Show for a browser that is up.
      await expect(row(page, browser.id, `-${browser.action}`)).toBeVisible();
      if (browser.state === 'setup_required') await expect(line.locator('button').first()).toBeDisabled();
    }
    if (selected) await expect(row(page, selected)).toHaveAttribute('data-selected', 'true');
    else {
      await expect(page.locator('[data-testid="browser-none"]')).toBeVisible();
      await expect(page.locator('[data-testid="browser-picker"] [data-selected]')).toHaveCount(0);
    }
  });

  test('a browser of the person is set up on its own setup page', async ({ page }) => {
    const { read, post, api } = await status();
    const before = await read();
    const target = before.browsers.find((b) => !b.hidden && b.needs === 'name');
    test.skip(!target, 'this machine has no browser profile waiting to be set up');
    // Set up asks the backend to open the setup page inside that profile; the window itself is
    // not started here, so the request is answered by a stub and its body checked.
    let asked: Record<string, unknown> | null = null;
    await page.route('**/browser-open', (route) => {
      asked = route.request().postDataJSON();
      return route.fulfill({ json: { status: 'SUCCESS', data: { browser: target!.id, opened: true } } });
    });
    try {
      await openMenu(page);
      await row(page, target!.id, '-setup').click();
      await expect.poll(() => asked).toEqual({ browser: target!.id, setup: true, url: '', front: true, tab: '' });
      // The page the profile would show: a plain SDK page; serving it marks the browser with its id.
      const setup = await api.get(`/api/v1/browser-setup?browser=${encodeURIComponent(target!.id)}`);
      expect(await setup.text()).toContain('/sdk/flowpad-sdk.js');
      expect(setup.headers()['set-cookie']).toContain('HttpOnly');
      expect((await (await api.get('/api/v1/browser-setup/whoami')).json()).data.browser_id).toBe(target!.id);
      // The page saves through the SDK's rename, the project's browser-name action.
      expect((await post('browser-name', { browser: target!.id, name: 'QA set up' })).status()).toBe(200);
      const named = (await read()).browsers.find((b) => b.id === target!.id)!;
      expect(named.name).toBe('QA set up');
      expect(named.needs).not.toBe('name');
      // The first browser a person sets up becomes the selected one.
      if (!before.selected) expect((await read()).selected).toBe(target!.id);
      expect((await post('browser-name', { browser: target!.id, name: '' })).status()).toBe(400);
    } finally {
      unmap(target!.id);
      await post('set-browser', { browser: before.selected });
    }
  });

  test('a browser is renamed, hidden and shown again', async ({ page }) => {
    const { read, post } = await status();
    const { browsers, selected, session } = await read();
    const target = browsers.find((b) => !b.hidden && b.id !== selected && b.id !== session.browser && b.needs !== 'name')!;
    try {
      await openMenu(page);
      // A browser that can be picked is renamed from the pencil its name shows on hover.
      if (target.pickable) {
        await row(page, target.id, '-edit').click();
      } else {
        await row(page, target.id, '-more').click();
        await row(page, target.id, '-rename').click();
      }
      await row(page, target.id, '-name-input').fill('QA renamed');
      await row(page, target.id, '-name-input').press('Enter');
      await expect(row(page, target.id)).toContainText('QA renamed');

      await row(page, target.id, '-more').click();
      await row(page, target.id, '-hide').click();
      await expect(row(page, target.id)).toHaveCount(0);
      await page.locator('[data-testid="browser-list-all"]').click();
      await expect(row(page, target.id, '-state')).toHaveAttribute('data-hidden', 'true');
      await row(page, target.id, '-unhide').click();
      await page.locator('[data-testid="browser-list-active"]').click();
      await expect(row(page, target.id)).toBeVisible();
    } finally {
      unmap(target.id);
      await post('browser-hidden', { browser: target.id, hidden: false });
    }
  });

  test('picking a row selects it on this computer', async ({ page }) => {
    const { read, post } = await status();
    const { browsers, selected } = await read();
    const other = browsers.find((b) => b.pickable && !b.hidden && b.id !== selected);
    test.skip(!other, 'this machine has no other browser that is set up');
    try {
      await openMenu(page);
      await row(page, other!.id).locator('button').first().click();
      await expect(row(page, other!.id)).toHaveAttribute('data-selected', 'true');
      expect((await read()).selected).toBe(other!.id);
      // Flowpad's internal browser is never selected: it runs only when it is named.
      expect((await post('set-browser', { browser: 'chrome:agent-default' })).status()).toBe(400);
    } finally {
      await post('set-browser', { browser: selected });
    }
  });

  test('a browser made, renamed and deleted outside the menu shows at once', async ({ page }) => {
    const { read, post, folder } = await status();
    // As in a person's own terminal: in the project's folder, and in no session.
    const run = (...args: string[]) => flow(['browser', ...args], undefined, { cwd: folder, env: { FLOWPAD_EXECUTION_SCOPE: '' } });
    const before = await read();
    const name = `QA made ${Date.now()}`;
    let id = '';
    // The menu's own 5-second check runs on the page's clock: stopped, only the change itself can move a row.
    await page.clock.install();
    await openMenu(page);
    await page.clock.pauseAt(new Date(Date.now() + 60_000));
    try {
      const made = await post('browser-create', { name });
      expect(made.status()).toBe(200);
      id = (await made.json()).data.browser.id;
      await expect(row(page, id)).toContainText(name);
      await expect(row(page, id, '-open')).toBeVisible();
      expect(run('rename', id, 'QA phone')).toMatchObject({ code: 0 });
      await expect(row(page, id)).toContainText('QA phone');
      expect(run('delete', id, '--yes')).toMatchObject({ code: 0 });
      await expect(row(page, id)).toHaveCount(0);
      expect((await read()).selected).toBe(before.selected);
    } finally {
      if (id) await post('browser-delete', { browser: id });
    }
  });
});

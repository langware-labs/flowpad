import { expect, test, type Page } from '@playwright/test';
import type { IBrowser } from '@sdk';
import { apiContext } from '../_shared/api';
import { adjusted } from '../../adjustableTimeout';

// The footer's browser menu: one row per browser profile, each in a typed state.
// Structural only (no LLM, starts no browser). Which browsers a machine has differs,
// so the rows are checked against what `browser-status` answers.

const SETUP = ['ready', 'needs_setup'];
const CONNECTION = ['live', 'idle', 'failed'];
const STATUS = ['unsupported', 'needs_setup', 'failed', 'live', 'idle'];

const row = (page: Page, id: string, part = '') => page.locator(`[data-testid="browser-row-${id}${part}"]`);

async function status() {
  const api = await apiContext();
  const projects = (await (await api.get('/api/v1/graph/project')).json()).data;
  const project = (Array.isArray(projects) ? projects : projects.items)[0].id as string;
  const read = async () =>
    (await (await api.get(`/api/v1/graph/project/${project}/browser-status`)).json()).data as {
      browsers: IBrowser[];
      effective_browser: string;
    };
  const post = (action: string, body: Record<string, unknown>) => api.post(`/api/v1/graph/project/${project}/${action}`, { data: body });
  return { read, post };
}

async function openMenu(page: Page) {
  await page.addInitScript(() => localStorage.setItem('llm-setup-modal-seen', 'true'));
  await page.goto('/dock/home');
  await page.locator('[data-testid="footer-browser-chip"]').click({ timeout: adjusted(30_000) });
  await expect(page.locator('[data-testid="browser-picker"]')).toBeVisible();
}

test.describe('Footer browser menu', () => {
  test('one row per browser, each in a known state', async ({ page }) => {
    const { browsers, effective_browser } = await (await status()).read();
    const shown = browsers.filter((b) => !b.hidden);
    await openMenu(page);
    await expect(page.locator('[data-testid="browser-picker"] [data-status]')).toHaveCount(shown.length);
    for (const browser of shown) {
      const line = row(page, browser.id);
      expect(SETUP).toContain(await line.getAttribute('data-setup'));
      expect(CONNECTION).toContain(await line.getAttribute('data-connection'));
      expect(STATUS).toContain(await line.getAttribute('data-status'));
      const first = browser.transports[0];
      if (first.setup === 'needs_setup' && first.install_url) {
        await expect(row(page, browser.id, '-install')).toBeVisible();
        await expect(row(page, browser.id, '-open')).toHaveCount(0);
      }
    }
    await expect(row(page, effective_browser)).toHaveAttribute('data-selected', 'true');
  });

  test('a browser is renamed, hidden and shown again', async ({ page }) => {
    const { read, post } = await status();
    const { browsers, effective_browser } = await read();
    const target = browsers.find((b) => !b.hidden && b.id !== effective_browser)!;
    try {
      await openMenu(page);
      await row(page, target.id, '-more').click();
      await row(page, target.id, '-rename').click();
      await row(page, target.id, '-name-input').fill('QA renamed');
      await row(page, target.id, '-name-input').press('Enter');
      await expect(row(page, target.id)).toContainText('QA renamed');

      await row(page, target.id, '-more').click();
      await row(page, target.id, '-hide').click();
      await expect(row(page, target.id)).toHaveCount(0);
      await page.locator('[data-testid="browser-list-all"]').click();
      await expect(row(page, target.id)).toContainText('hidden');
      await row(page, target.id, '-show').click();
      await page.locator('[data-testid="browser-list-active"]').click();
      await expect(row(page, target.id)).toBeVisible();
    } finally {
      await post('browser-name', { browser: target.id, name: '' });
      await post('browser-hidden', { browser: target.id, hidden: false });
    }
  });

  test('picking a row makes it the project default on this computer', async ({ page }) => {
    const { read, post } = await status();
    const { browsers, effective_browser } = await read();
    const other = browsers.find((b) => b.pickable && !b.hidden && b.id !== effective_browser);
    test.skip(!other, 'this machine has one browser a session can be given');
    try {
      await openMenu(page);
      await row(page, other!.id).locator('button').first().click();
      await expect(row(page, other!.id)).toHaveAttribute('data-selected', 'true');
      await expect(page.locator('[data-testid="browser-source"]')).toHaveAttribute('data-source', 'pick');
      await page.locator('[data-testid="browser-unpick"]').click();
      await expect(row(page, effective_browser)).toHaveAttribute('data-selected', 'true');
    } finally {
      await post('set-browser', { browser: '' });
    }
  });
});

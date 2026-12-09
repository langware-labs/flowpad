import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { api, hubUnavailable, startRig, stopRig, USER_A, type Rig } from './rig';

/**
 * Flowpad profiles, end to end: add a profile from the account menu, land in it, switch back,
 * rename, the same account refused, remove — on a throwaway default profile (rig.ts).
 */

interface Listed {
  instance: string;
  name: string | null;
  email: string | null;
  running: boolean;
  current: boolean;
}

let rig: Rig;
let skip: string | null = null;

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  skip = await hubUnavailable();
  if (!skip) rig = await startRig();
});

test.afterAll(() => {
  if (rig) stopRig(rig);
});

test.beforeEach(() => {
  test.skip(!!skip, skip ?? '');
});

const listed = async () => (await api<{ profiles: Listed[] }>(rig, 'GET', '')).profiles;

async function openMenu(page: Page) {
  await page.getByTestId('agent-page-user-avatar').click();
  await expect(page.getByTestId('user-menu-header')).toBeVisible();
}

test('add a profile: a different account signs in and the window moves to it', async ({ page }) => {
  await page.goto(rig.enterUrl);
  await openMenu(page);
  await expect(page.getByTestId('user-menu-email')).toHaveText(USER_A);
  await expect(page.getByTestId('profile-list')).toHaveCount(0); // one profile: no list

  await page.getByTestId('add-profile').click();
  await expect(page.getByTestId('add-profile-dialog')).toBeVisible();
  await page.waitForURL((url) => url.port !== new URL(rig.api).port);

  const profiles = await listed();
  expect(profiles.map((p) => p.instance)).toEqual(['prod', 'prod-2']);
  expect(profiles[1].email).not.toBe(USER_A);
  expect(profiles[1].running).toBe(true);

  // In the new profile the menu shows ITS account, and lists the first profile.
  await openMenu(page);
  await expect(page.getByTestId('user-menu-header')).not.toContainText(USER_A);
  await expect(page.getByTestId('profile-row')).toHaveCount(1);
  await expect(page.getByTestId('profile-row')).toContainText(USER_A);
});

test('switch back from the menu, and rename a profile inline', async ({ page }) => {
  await page.goto(rig.enterUrl);
  await openMenu(page);
  const row = page.getByTestId('profile-row');
  await row.hover();
  await row.getByTestId('profile-rename').click();
  await row.getByTestId('profile-rename-input').fill('Personal');
  await row.getByTestId('profile-rename-save').click();
  await expect(row).toContainText('Personal');
  expect((await listed())[1].name).toBe('Personal');

  // Open it, then come back through ITS menu.
  await row.getByTestId('profile-open').click();
  await page.waitForURL((url) => url.port !== new URL(rig.api).port);
  await openMenu(page);
  await page.getByTestId('profile-open').click();
  await page.waitForURL((url) => url.port === new URL(rig.api).port);
  await openMenu(page);
  await expect(page.getByTestId('user-menu-header')).toContainText(USER_A);
  await expect(page.getByTestId('profile-row')).toContainText('Personal'); // the name survived both loads
});

test('the same account again is refused and leaves nothing behind', async ({ page }) => {
  await page.goto(rig.enterUrl);
  await openMenu(page);
  await page.getByTestId('add-profile').click();
  await expect(page.getByTestId('add-profile-dialog')).toHaveAttribute('data-step', 'duplicate');
  await expect(page.getByTestId('add-profile-retry')).toBeVisible();
  await page.getByTestId('add-profile-cancel').click();

  expect((await listed()).map((p) => p.instance)).toEqual(['prod', 'prod-2']);
  expect(fs.readdirSync(rig.instances).filter((name) => name.startsWith('prod')).sort()).toEqual(['prod', 'prod-2']);
});

test('remove deletes the profile and keeps the projects; stopping the default stops the rest', async () => {
  const project = path.join(rig.home, 'Flowpad workspace', 'kept');
  fs.mkdirSync(project, { recursive: true });
  const again = await api<{ instance: string }>(rig, 'POST', ''); // cancelled before it is a profile
  await api(rig, 'DELETE', `/${again.instance}`);
  expect(fs.existsSync(path.join(rig.instances, again.instance))).toBe(false);

  expect((await listed())[1].running).toBe(true);
  rig.flow('stop');
  const pid = JSON.parse(fs.readFileSync(path.join(rig.instances, 'prod-2', 'profile.json'), 'utf8'));
  expect(pid.port).toBeGreaterThan(0);
  await expect
    .poll(async () => fetch(`http://localhost:${pid.port}/health/status`).then(() => 'up', () => 'down'))
    .toBe('down');

  rig.flow('start', 'service');
  await api(rig, 'DELETE', '/prod-2');
  expect(fs.existsSync(path.join(rig.instances, 'prod-2'))).toBe(false);
  expect(fs.existsSync(project)).toBe(true);
});

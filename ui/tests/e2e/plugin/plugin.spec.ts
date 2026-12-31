/** The person who makes a plugin: from a project that has none to a release, and everything that can go wrong. */
import { expect, type Page, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import * as fs from 'node:fs';
import * as path from 'node:path';

import { Rig } from './_rig';

let rig: Rig;
/** The sample project with its plugin already in it. One id is one plugin on a computer, so each has its own. */
const withPlugin = (block = '') =>
  `import uuid; write_project(root); write_plugin(root, id=str(uuid.uuid4()), ${block})`;
const GITHUB_ONLY = withPlugin('places={"flowpad": False}');

test.beforeAll(() => (rig = new Rig()).start());
test.afterAll(() => rig.stop());
test.beforeEach(({ page }) => page.addInitScript(() => localStorage.setItem('llm-setup-modal-seen', 'true')));

const tab = (page: Page, name: string) => page.getByTestId(`plugin-tab-${name}`).click();

/** In the dialog: a project that has one plugin also shows "Plugin" as a heading, behind it. */
async function newPlugin(page: Page): Promise<void> {
  await page.getByTestId('project-home-new').click();
  await page.getByRole('dialog').getByText('Plugin', { exact: true }).click();
}

async function openPlugin(page: Page, projectId: string, name = 'support-kit'): Promise<void> {
  await page.goto(`/dock/project/${projectId}`);
  await page.getByTestId(`project-plugin-row-${name}`).click();
  await expect(page.getByTestId('project-plugin')).toBeVisible();
}

/** Release what the dialog proposes, and wait until people can install it. */
async function release(page: Page, version: string): Promise<void> {
  await page.getByTestId('plugin-release').click();
  await expect(page.getByTestId('plugin-release-confirm')).toHaveText(`Release ${version}`);
  await page.getByTestId('plugin-release-confirm').click();
  await expect(page.getByTestId(`plugin-release-${version}`).getByTestId('plugin-place-github')).toContainText('Live');
}

test('make a plugin, fix it and release it', async ({ page }) => {
  const { id, root, hub } = await rig.project('support-kit', 'write_project(root, key=KEY)');
  const key = JSON.parse(
    fs.readFileSync(path.join(root, '.mcp.json'), 'utf8'),
  ).mcpServers.helpdesk.headers.Authorization.slice(7);

  await page.goto(`/dock/project/${id}`);
  await newPlugin(page);
  await page.getByTestId('new-plugin-create').click();

  // Contents: what each agent gets, and why one does not.
  await expect(page.getByTestId('plugin-part-row-triage-ticket')).toBeVisible();
  await expect(page.getByTestId('plugin-stays')).toContainText('kit-maintainer');
  await page.getByTestId('plugin-part-row-reply-reviewer').getByTestId('plugin-cell-codex').click();
  await expect(page.getByTestId('plugin-cell-why')).toContainText('Codex plugins hold no subagents.');
  await page.keyboard.press('Escape');

  // Try it: a session of its own, with the plugin in it.
  await page.getByTestId('plugin-try').click();
  await expect(page.getByTestId('try-plugin-bar')).toContainText('Trying support-kit');
  await page
    .getByPlaceholder(/Message/)
    .first()
    .fill('Triage ticket 4812');
  await page.keyboard.press('Enter');
  await expect(page.getByText(/Mock reply/).first()).toBeVisible();
  await page.getByTestId('try-plugin-done').click();
  await expect(page.getByTestId('project-plugin')).toBeVisible();

  // Settings: not signed in to Flowpad, so it goes to GitHub and the two directories.
  await tab(page, 'settings');
  for (const place of ['flowpad', 'claude', 'codex']) await page.getByTestId(`plugin-place-switch-${place}`).click();
  await expect(page.getByTestId('plugin-place-switch-flowpad')).not.toBeChecked();
  await expect(page.getByTestId('plugin-place-switch-codex')).toBeChecked();

  // Checks: the key in a file blocks a release; one click takes it out.
  await expect(page.getByTestId('plugin-release')).toBeDisabled();
  await tab(page, 'checks');
  await expect(page.getByTestId('plugin-check-key_in_file')).toBeVisible();
  await page.getByTestId('plugin-fix').click();
  await expect(page.getByTestId('plugin-fixed-key_in_file')).toBeVisible();
  expect(fs.readFileSync(path.join(root, '.mcp.json'), 'utf8')).not.toContain(key);

  await release(page, '1.0.0');
  const files = rig.git(hub, 'ls-tree', '-r', '--name-only', 'v1.0.0').split('\n');
  expect(files).toEqual(expect.arrayContaining(['plugin.json', 'README.md', 'skills/triage-ticket/SKILL.md']));
  expect(files.filter((f) => /kit-maintainer|\.env|^docs|^tests/.test(f))).toEqual([]);
  expect(rig.git(hub, 'rev-parse', 'v1.0.0^{commit}')).toBe(rig.git(hub, 'rev-parse', 'release'));
  expect(rig.git(hub, 'grep', '-c', 'HELPDESK_KEY', 'v1.0.0')).not.toBe('');
  expect(() => rig.git(hub, 'grep', '-F', key, 'v1.0.0', 'main')).toThrow();
  expect(rig.git(root, 'branch', '--show-current')).toBe('main');

  // The directories: the person says what Claude's answered, and uploads the file for Codex.
  const claude = page.getByTestId('plugin-place-claude');
  await expect(claude).toContainText('Submit it once.');
  await claude.getByTestId('plugin-place-mark').click();
  await page.getByTestId('plugin-place-mark-live').click();
  await expect(claude).toContainText('People there get 1.0.0.');
  await page.context().route('https://**', (route) => route.abort());
  const [download, opened] = await Promise.all([
    page.waitForEvent('download'),
    page.waitForEvent('popup'),
    page.getByTestId('plugin-place-upload').click(),
  ]);
  expect(opened.url()).toContain('developers.openai.com');
  const held = execFileSync('unzip', ['-Z1', await download.path()], { encoding: 'utf8' });
  expect(held).toContain('skills/triage-ticket/SKILL.md');
  expect(held).not.toContain('hook');
  await expect(page.getByTestId('plugin-place-codex')).toContainText('In review');
});

test('two plugins in one project are released apart', async ({ page }) => {
  const { id, root, hub } = await rig.project('two-kits', GITHUB_ONLY);
  await page.goto(`/dock/project/${id}`);
  await newPlugin(page);
  await page.getByTestId('new-plugin-name').fill('reply-kit');
  await page.getByTestId('new-plugin-create').click();
  await expect(page.getByTestId('project-plugin')).toContainText('reply-kit');
  expect(fs.existsSync(path.join(root, 'plugins/reply-kit/plugin.json'))).toBe(true);
  await tab(page, 'settings');
  await page.getByTestId('plugin-place-switch-flowpad').click();
  await release(page, '1.0.0');

  // By clicks from here on: each full load of the app from the dev server takes a large part of this test's time.
  await page.getByTestId('top-nav-project').click();
  await expect(page.getByTestId('project-plugin-row-reply-kit')).toContainText('1.0.0');
  await expect(page.getByTestId('project-plugin-row-support-kit')).toContainText('Not released');
  expect(rig.git(hub, 'tag')).toBe('reply-kit--v1.0.0');
  await page.getByTestId('project-plugin-row-support-kit').click();
  await release(page, '1.0.0');
  expect(rig.git(hub, 'tag').split('\n').sort()).toEqual(['reply-kit--v1.0.0', 'v1.0.0']);
});

test('taking a part away is a new major version, and Keep brings it back', async ({ page }) => {
  const { id } = await rig.project('gone-kit', GITHUB_ONLY);
  await openPlugin(page, id);
  await release(page, '1.0.0');

  await tab(page, 'contents');
  await page.getByTestId('plugin-add-parts').click();
  await page.getByRole('dialog').locator('li', { hasText: 'draft-reply' }).getByRole('checkbox').click();
  await page.getByTestId('plugin-parts-save').click();
  await expect(page.getByTestId('plugin-part-row-draft-reply')).toContainText('Gone');

  await page.getByTestId('plugin-release').click();
  await expect(page.getByTestId('plugin-release-confirm')).toHaveText('Release 2.0.0');
  await page.getByTestId('plugin-keep').click();
  await expect(page.getByTestId('plugin-release-confirm')).toHaveText('Release 1.0.1');
  await expect(page.getByTestId('plugin-release-notes')).toHaveValue(/draft-reply will go away in a later version\./);
});

test('a place that refuses waits alone, and a release cut off midway is finished once', async ({ page }) => {
  const { id, root, hub } = await rig.project('stop-kit', withPlugin());
  await openPlugin(page, id);
  await release(page, '1.0.0');
  const flowpad = page.getByTestId('plugin-release-1.0.0').getByTestId('plugin-place-flowpad');
  await expect(flowpad).toContainText('Sign in to Flowpad');
  await flowpad.getByTestId('plugin-place-retry').click();
  await expect(flowpad).toContainText('Sign in to Flowpad');

  await tab(page, 'settings');
  await page.getByTestId('plugin-place-switch-flowpad').click();
  fs.appendFileSync(path.join(root, '.claude/skills/triage-ticket/SKILL.md'), '\nSuggest an owner.\n');
  rig.git(root, 'commit', '-qam', 'triage-ticket suggests an owner');

  // "GitHub" has the release and is slow to say so, and Flowpad dies before it hears.
  const slow = path.join(hub, 'slow');
  fs.writeFileSync(slow, '');
  fs.writeFileSync(
    path.join(hub, 'hooks/post-receive'),
    `#!/bin/sh\ngrep -q refs/tags/ && while [ -e '${slow}' ]; do sleep 0.1; done\nexit 0\n`,
    { mode: 0o755 },
  );
  await page.getByTestId('plugin-release').click();
  await expect(page.getByTestId('plugin-release-confirm')).toHaveText('Release 1.0.1');
  await page.getByTestId('plugin-release-confirm').click();
  await expect.poll(() => rig.git(hub, 'tag')).toContain('v1.0.1');
  await expect(page.getByTestId('plugin-release-steps').locator('[data-state="running"]')).toBeVisible();
  await rig.crash();
  fs.rmSync(slow);
  const arrived = rig.git(hub, 'rev-parse', 'v1.0.1');
  await rig.start();

  await openPlugin(page, id);
  await tab(page, 'releases');
  await expect(page.getByText('Flowpad was restarted. Nothing is lost')).toBeVisible();
  await page.getByTestId('plugin-release-continue').click();
  await expect(page.getByTestId('plugin-release-1.0.1').getByTestId('plugin-place-github')).toContainText('Live');
  expect(rig.git(hub, 'rev-parse', 'v1.0.1')).toBe(arrived);
  expect(rig.git(hub, 'rev-list', '--count', 'release')).toBe('2');
});

test('withdrawing a version gives people the one before it again', async ({ page }) => {
  const { id, root, hub } = await rig.project('back-kit', GITHUB_ONLY);
  await openPlugin(page, id);
  await release(page, '1.0.0');
  fs.appendFileSync(path.join(root, '.claude/skills/draft-reply/SKILL.md'), '\nCount twice.\n');
  rig.git(root, 'commit', '-qam', 'draft-reply counts');
  await openPlugin(page, id);
  await release(page, '1.0.1');

  await page.getByTestId('plugin-withdraw').click();
  await page.getByTestId('plugin-withdraw-why').fill('It counts some tickets twice.');
  await page.getByTestId('plugin-withdraw-confirm').click();
  await expect(page.getByTestId('plugin-release-1.0.2').getByTestId('plugin-place-github')).toContainText('Live');
  await expect(page.getByTestId('plugin-release-1.0.1')).toContainText('Withdrawn');
  await expect(page.getByTestId('plugin-release-1.0.1')).toContainText('It counts some tickets twice.');
  const skill = (version: string) => rig.git(hub, 'show', `v${version}:skills/draft-reply/SKILL.md`);
  expect(skill('1.0.2')).toBe(skill('1.0.0'));
  expect(rig.git(hub, 'show', 'v1.0.2:CHANGELOG.md')).toContain('It counts some tickets twice.');
});

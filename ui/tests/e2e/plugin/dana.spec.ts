/** The person who uses a plugin: finds its page, installs it in a project, gives it a key, and updates it. */
import { expect, test } from '@playwright/test';
import * as fs from 'node:fs';
import * as path from 'node:path';

import { BE_PORT, DANA, HUB, Rig } from './_rig';

const at = (page: string) => `http://localhost:${DANA.fe}${page}`;

test.skip(!HUB, 'needs PLUG_HUB_URL, a local test hub');

let maker: Rig;
let dana: Rig;

test.beforeAll(async () => {
  maker = new Rig({ port: BE_PORT, hub: HUB, email: 'plugin-maker@local.test' });
  dana = new Rig({ port: DANA.be, hub: HUB, email: 'plugin-dana@local.test', github: maker.github });
  await Promise.all([maker.start(), dana.start()]);
});
test.afterAll(() => Promise.all([maker?.stop(), dana?.stop()]));

test('install a plugin from its page, give it a key, use it, update it', async ({ page, context }) => {
  await context.addInitScript(() => localStorage.setItem('llm-setup-modal-seen', 'true'));
  const { id, root } = await maker.project(
    'support-kit',
    'import uuid; write_project(root); write_plugin(root, id=str(uuid.uuid4()))',
  );
  const release = async (version: string) => {
    await page.getByTestId('plugin-release').click();
    await expect(page.getByTestId('plugin-release-confirm')).toHaveText(`Release ${version}`);
    await page.getByTestId('plugin-release-confirm').click();
    await expect(page.getByTestId(`plugin-release-${version}`).getByTestId('plugin-place-flowpad')).toContainText(
      'Live',
    );
  };

  await page.goto(`/dock/project/${id}`);
  await page.getByTestId('project-publish').click();
  await expect(page.getByTestId('project-publish')).toHaveAttribute('data-state', 'published');
  await maker.call(`/project/${id}/share`, { recipients: ['plugin-dana@local.test'] });
  await page.getByTestId('project-plugin-row-support-kit').click();
  await release('1.0.0');
  await page.getByTestId('plugin-place-page').click();
  await expect(page.getByTestId('discover-plugin-header')).toBeVisible();

  // Dana opens the same page in her own Flowpad and installs it in her project.
  const hers = await context.newPage();
  const care = await dana.open('customer-care');
  await hers.goto(at(`/dock/project/${care}`));
  await expect(hers.getByTestId('project-home-new')).toBeVisible();
  await hers.goto(at(new URL(page.url()).pathname));
  await expect(hers.getByTestId('discover-plugin-header')).toContainText('1.0.0');
  await hers.getByTestId('install-button').click();
  const dialog = hers.getByTestId('add-asset-dialog');
  await expect(dialog).toContainText('It runs by itself: mask-secrets');
  await expect(dialog).toContainText('It asks for your own helpdesk key');
  await expect(hers.getByTestId('add-asset-project')).toContainText('customer-care');
  await hers.getByTestId('add-asset-install').click();

  // It is a package of hers: no agent of the maker's, and it asks for her key.
  const row = hers.getByTestId('dependency-row');
  await expect(row).toContainText('1.0.0');
  await expect(hers.getByText('kit-maintainer')).toHaveCount(0);
  await hers.getByTestId('plugin-package-key').click();
  await hers.getByTestId('credential-key-update-HELPDESK_KEY').click();
  await hers.getByTestId('credential-key-value-HELPDESK_KEY').fill('sample-key-of-dana');
  await hers.getByTestId('credential-key-set-HELPDESK_KEY').click();
  await hers.getByTestId('credential-edit-close').click();
  await expect(hers.getByTestId('plugin-package-key')).toHaveCount(0);

  // A session in her project has the plugin, with nothing to turn on.
  await hers.getByTestId('project-home-start-session').getByText('Vibe', { exact: true }).click();
  await hers.getByRole('textbox').last().fill('Triage ticket 4812');
  await hers.keyboard.press('Enter');
  await expect(hers.getByText(/Mock reply/).first()).toBeVisible();
  expect(dana.sessionPlugins()).toContain('support-kit');

  // The maker sees somebody uses it, and releases the next one.
  await page.goBack();
  await expect(page.getByTestId('plugin-place-flowpad')).toContainText('1 person uses it');
  fs.appendFileSync(path.join(root, '.claude/skills/triage-ticket/SKILL.md'), '\nSuggest an owner.\n');
  maker.git(root, 'commit', '-qam', 'triage-ticket suggests an owner');
  await page.reload();
  await release('1.0.1');

  await hers.goto(at(`/dock/project/${care}`));
  await hers.getByTestId('plugin-package-update').click();
  await expect(row).toContainText('1.0.1');
  await expect(hers.getByTestId('plugin-package-update')).toHaveCount(0);
});

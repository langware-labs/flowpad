import { expect, test } from '@playwright/test';
import { promises as fs } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { apiBase } from '../_shared/api';

const API = apiBase();

test('a VFS editor URL selects the real file in the Files tree', async ({ page, request }) => {
  await page.addInitScript(() => {
    try {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    } catch {
      /* sandboxed frame (mcp-ui): no storage, and nothing there needs the flag */
    }
  });
  // Projects inside os.tmpdir() are intentionally excluded from Documents vaults
  // (is_indexable_project_folder), so mint the disposable root under
  // ~/.flowpad-qa-roots/ and resolve its canonical path for VFS URL parity.
  const qaRoots = path.join(os.homedir(), '.flowpad-qa-roots');
  await fs.mkdir(qaRoots, { recursive: true });
  const root = await fs.realpath(await fs.mkdtemp(path.join(qaRoots, 'flowpad-vfs-selection-')));
  const file = path.join(root, 'docs', 'agent', 'interface.md');
  await fs.mkdir(path.dirname(file), { recursive: true });
  await fs.writeFile(file, '# Interface\n');

  const created = await request.post(`${API}/api/v1/graph/project`, {
    data: { name: path.basename(root), fs_storage_mount_path: root },
  });
  expect(created.status()).toBe(200);
  const projectId = (await created.json()).data.id as string;

  try {
    const vfs = `compute_node-@local/${file.replace(/^\/+/, '')}`;
    await page.goto(
      `/dock/assets/editor/markdown/vfs/${vfs}?editorMode=view&viewMode=standard&scope-mode=project&scope-activeProjectId=${projectId}`,
    );

    await expect(page.getByRole('button', { name: 'view', exact: true })).toBeVisible();
    // Opening the page selects the project, and selecting a project indexes it
    // (auto-index, `every_selection`): a few seconds in, the file IS a markdown
    // entity and the top bar re-addresses it as one. Wait for that settled state
    // — asserting the bar before it lands reads whichever side of the index won.
    await expect
      .poll(async () => (await (await request.get(`${API}/api/v1/assets/entity`, { params: { path: file } })).json()).data?.type)
      .toBe('markdown');
    // The editor's identity row moved into the top navigation bar: the current
    // crumb names the file and its details popover carries the path, the copy
    // button and the reveal actions. Discuss sits in the bar's action cluster.
    const crumb = page.getByTestId('top-nav-crumb-details-trigger');
    await expect(crumb).toContainText('interface');
    await expect(crumb.locator('svg')).toBeVisible();
    await crumb.click();
    const details = page.getByTestId('top-nav-crumb-details');
    await expect(details).toContainText('interface.md');
    await expect(details.getByTestId('top-nav-crumb-copy-path')).toContainText('/docs/agent/interface.md');
    await expect(details.getByTestId('top-nav-crumb-open-files')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(details).toBeHidden();
    // The indexed file is an entity, so the bar's cluster is the entity toolbar
    // (Share); Chat with the doc is the viewer's own toggle (or its strip).
    const topBar = page.getByTestId('top-nav-bar');
    await expect(topBar.getByTestId('entity-actions-share')).toBeVisible();
    await expect(page.getByTestId('vibe-switch').or(page.getByTestId('viewer-chat-strip')).first()).toBeVisible();
    await expect(page.getByTestId('assets-page-header')).toHaveCount(0);

    const editorHeader = page.getByTestId('asset-editor-header');
    await expect(editorHeader.getByText('interface.md', { exact: true })).toHaveCount(0);
    await expect(editorHeader.locator('[data-entity-location]')).toHaveCount(0);
    await expect(editorHeader.getByTestId('markdown-editor-copy-content')).toBeVisible();
    // Discuss is the viewer's one Chat toggle (983df222b), not a top-bar action.
    await expect(page.getByTestId('vibe-switch')).toHaveCount(1);
    await editorHeader.getByTestId('editor-mode-chip-editor').click();
    const embeddedToolbar = editorHeader.getByTestId('milkdown-toolbar');
    await expect(embeddedToolbar).toBeVisible();
    await expect(embeddedToolbar).toHaveAttribute('data-embedded', 'true');
    await expect(editorHeader.getByTestId('milkdown-toolbar-table')).toBeVisible();
    await expect(page.locator('[data-testid="milkdown-toolbar"][data-embedded="false"]')).toHaveCount(0);
    // The open file shows under Documents and under Files; the tree highlights it ONCE, in the
    // first root that holds it (e30dce41f), and the highlighted row offers "Show in Files".
    const assetsTree = page.getByTestId('navigator-panel-assets').getByRole('tree');
    const selected = assetsTree.locator('[role="treeitem"][aria-selected="true"]');
    await expect(selected).toHaveCount(1);
    await expect(selected).toContainText('interface.md');
    const filesRoot = assetsTree.locator('[data-browseable-id^="fs-root:"]');
    const filesRow = filesRoot.getByRole('treeitem', { name: /interface\.md/i });
    await expect(filesRow).toHaveAttribute('aria-selected', 'false');
    const reveal = selected.getByTestId('browseable-toolbar-reveal');
    await expect(reveal).toHaveAttribute('aria-label', 'Show in Files');
    await reveal.click();
    // The highlight moves to the real file in the Files tree, still exactly one.
    await expect(filesRow).toHaveAttribute('aria-selected', 'true');
    await expect(selected).toHaveCount(1);
  } finally {
    await request.delete(`${API}/api/v1/graph/project/${projectId}`).catch(() => undefined);
    await fs.rm(root, { recursive: true, force: true });
  }
});

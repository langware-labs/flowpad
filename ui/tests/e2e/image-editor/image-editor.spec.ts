/**
 * Browser scenario — the smart image editor, end to end, against a live endpoint.
 *
 *   1. An image opens in the viewer with an Edit button; Edit opens the editor on v1.
 *   2. Brush paints the sky, the prompt says what to change; the price shows 3 options.
 *   3. Generate draws three real options; only the painted area changed (paste-back).
 *   4. Keep makes v2: History shows v1 and v2, the before/after slider shows both.
 *   5. Save as new file writes <name>-v2 next to the image.
 *   6. Remove background → a transparent option on a checkerboard; Discard goes back to v2.
 *
 * Needs a disposable instance whose machine has an APIEndpoint serving `image.edit` (see the config).
 * Screens are saved under IE_SHOTS (default test-results/image-editor) for comparison with the mock.
 */
import { copyFileSync, existsSync, mkdirSync, readdirSync, rmSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const BE = `http://localhost:${process.env.IE_BE_PORT || '6001'}`;
const GRAPH = `${BE}/api/v1/graph`;
const SHOTS = resolve(process.env.IE_SHOTS || 'test-results/image-editor');
const SOURCE = process.env.IE_IMAGE || '';

const project = { id: '', root: '' };
let image = '';

async function post(url: string, body?: unknown): Promise<any> {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(60_000),
  });
  return r.json();
}

const shot = (page: Page, name: string) => page.screenshot({ path: join(SHOTS, `${name}.png`) });

test.beforeAll(async () => {
  if (!SOURCE || !existsSync(SOURCE)) throw new Error('IE_IMAGE must name a local image to edit');
  mkdirSync(SHOTS, { recursive: true });
  const created = await post(`${GRAPH}/project`, { type: 'project', name: `image-editor-e2e-${Date.now()}` });
  project.id = created?.data?.id;
  if (!project.id) throw new Error(`project create failed: ${JSON.stringify(created).slice(0, 200)}`);
  project.root = (await (await fetch(`${GRAPH}/project/${project.id}`)).json())?.data?.fs_storage_mount_path;
  if (!project.root) throw new Error(`project ${project.id} has no folder`);
  mkdirSync(join(project.root, 'images'), { recursive: true });
  image = join(project.root, 'images', 'lighthouse.jpg');
  copyFileSync(SOURCE, image);
});

test.afterAll(async () => {
  if (project.id) await fetch(`${GRAPH}/project/${project.id}`, { method: 'DELETE' }).catch(() => undefined);
  if (project.root) rmSync(project.root, { recursive: true, force: true });
});

test('paint, generate, keep, compare, save, remove background', async ({ page }) => {
  const url = `/dock/project/${project.id}/editor/image/vfs/compute_node-%40local${image}`;
  await page.goto(url);
  await expect(page.getByTestId('media-viewer-image')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId('media-viewer-edit')).toBeVisible();
  await shot(page, '01-viewer');

  // 2. The editor on v1.
  await page.getByTestId('media-viewer-edit').click();
  await expect(page.getByTestId('image-editor')).toBeVisible();
  await expect(page.getByTestId('image-editor-version-1')).toBeVisible();
  await expect(page.getByTestId('image-editor-download')).toBeVisible();
  await shot(page, '02-editor');

  // 3. Paint the sky and describe the change.
  await page.getByTestId('image-editor-tool-brush').click();
  const box = (await page.getByTestId('image-editor-mask').boundingBox())!;
  for (let y = box.y + 12; y < box.y + box.height * 0.42; y += 18) {
    await page.mouse.move(box.x + 8, y);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width - 8, y, { steps: 10 });
    await page.mouse.up();
  }
  await page.getByTestId('image-editor-prompt').fill('make it a warm sunset');
  await expect(page.getByText(/Selection · \d+% of image/)).toBeVisible();
  await shot(page, '03-selected');

  // 4. Three real options; the shown one changed only the selection.
  await page.getByTestId('image-editor-generate').click();
  await expect(page.getByTestId('image-editor-option-2')).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText('Changed only the selection')).toBeVisible();
  await expect(page.getByTestId('image-editor-notice')).toContainText('3 options');
  await shot(page, '04-options');

  // 5. Keep → v2 with history and the before/after slider.
  await page.getByTestId('image-editor-option-1').click();
  await page.getByTestId('image-editor-keep').first().click();
  await expect(page.getByTestId('image-editor-version-2')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId('image-editor-compare')).toBeVisible();
  await expect(page.getByTestId('image-editor-save-new')).toBeVisible();
  await shot(page, '05-compare');

  // 6. Save as new file.
  await page.getByTestId('image-editor-save-new').click();
  await expect
    .poll(() => readdirSync(join(project.root, 'images')).filter((f) => f.startsWith('lighthouse-v2')).length, {
      timeout: 30_000,
    })
    .toBe(1);

  // 6b. Download the kept version; the menu opens the generation folder.
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('image-editor-download').click()]);
  expect(dl.suggestedFilename()).toBe('lighthouse-v2.png');
  await page.getByTestId('image-editor-menu').click();
  await expect(page.getByTestId('image-editor-open-folder')).toBeVisible();
  await page.keyboard.press('Escape');

  // 7. Remove background → transparent option → Discard.
  await page.getByText('Remove background', { exact: true }).click();
  await expect(page.getByTestId('image-editor-discard')).toBeVisible({ timeout: 180_000 });
  await expect(page.getByTestId('image-editor-notice')).toContainText('Background removed');
  await shot(page, '06-transparent');
  await page.getByTestId('image-editor-discard').click();
  await expect(page.getByTestId('image-editor-discard')).toBeHidden();
  await expect(page.getByTestId('image-editor-version-2')).toBeVisible();

  // 8. Delete v2: the card goes and its file is removed from the history folder.
  await page.getByTestId('image-editor-delete-2').click();
  await expect(page.getByTestId('image-editor-version-2')).toBeHidden();
  const history = join(project.root, 'images', '.flowpad-edits', 'lighthouse.jpg');
  expect(readdirSync(history).filter((f) => f.startsWith('v2.'))).toEqual([]);
  // Every file the editor wrote is readable by everyone.
  for (const f of readdirSync(join(project.root, 'images')).filter((n) => n.startsWith('lighthouse-v2'))) {
    expect(statSync(join(project.root, 'images', f)).mode & 0o044).toBe(0o044);
  }
});

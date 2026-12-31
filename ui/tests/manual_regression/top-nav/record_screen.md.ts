/**
 * Record screen from the top bar — see record_screen.md.
 *
 * The real MediaRecorder path in Chromium, the real upload into the recordings temp folder,
 * the real share dialog, and the real move into the project — each proven on disk, through
 * the backend's own actions, never by a guessed path. Only the OS picker is stood in for:
 * `getDisplayMedia` answers with a canvas stream (see the init script), since a headless
 * box has no screen to capture.
 */
import fs from 'fs';
import path from 'path';
import { expect, test } from '@playwright/test';
import { apiContext } from '../_shared/api';

const FILE_NAME = /^screen-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z\.webm$/;

test('record, share, save to project', async ({ page }) => {
  // The picker's answer: a drawn canvas as the "screen" — a real MediaStream for MediaRecorder.
  await page.addInitScript(() => {
    navigator.mediaDevices.getDisplayMedia = () => {
      const canvas = document.createElement('canvas');
      canvas.width = 640;
      canvas.height = 360;
      const ctx = canvas.getContext('2d')!;
      let hue = 0;
      setInterval(() => {
        ctx.fillStyle = `hsl(${(hue += 7) % 360} 60% 40%)`;
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }, 100);
      return Promise.resolve(canvas.captureStream(15));
    };
  });

  const api = await apiContext();
  const folderRes = await api.get('/api/v1/graph/recording-folder');
  expect(folderRes.ok(), 'the backend names the recordings folder').toBeTruthy();
  const folder = (await folderRes.json()).data as { abs_path: string; compute_node_id: string };
  expect(folder.abs_path.endsWith(path.join('recordings'))).toBeTruthy();
  const before = new Set(fs.existsSync(folder.abs_path) ? fs.readdirSync(folder.abs_path) : []);

  await page.goto('/dock/home');
  const more = page.getByTestId('top-nav-more');
  const stop = page.getByTestId('top-nav-recording-stop');
  await expect(more).toBeVisible();

  // 1. The menu is the last control on the bar; nothing says "recording" while idle.
  await expect(stop).toHaveCount(0);
  const isLast = await more.evaluate((el) => {
    const bar = el.closest('[data-testid=top-nav-bar]') ?? el.parentElement!.parentElement!;
    const buttons = [...bar.querySelectorAll('button')];
    return buttons[buttons.length - 1] === el;
  });
  expect(isLast, 'the menu is the last button on the bar').toBe(true);

  // 2. Record screen in the menu → the stop button on the bar, before the menu.
  await more.click();
  await page.getByTestId('top-nav-more-record').click();
  await expect(stop).toBeVisible();
  await expect(stop).toHaveAttribute('data-recording', 'true');
  await expect(stop).toHaveAttribute('aria-label', 'Stop recording');
  const isBefore = await stop.evaluate(
    (a, b) => Boolean(a.compareDocumentPosition(b as Element) & Node.DOCUMENT_POSITION_FOLLOWING),
    await more.elementHandle(),
  );
  expect(isBefore, 'the stop button sits before the menu').toBe(true);
  await page.waitForTimeout(2000);
  await expect(stop).toContainText(/00:0[1-9]/);

  // 3. Stop → the dialog, and the file on disk in the folder the backend named.
  await stop.click();
  const dialog = page.getByTestId('recording-ready-dialog');
  await expect(dialog).toBeVisible();
  const fileName = (await page.getByTestId('recording-file-name').textContent())?.trim() ?? '';
  expect(fileName).toMatch(FILE_NAME);
  const tempFile = path.join(folder.abs_path, fileName);
  await expect.poll(() => fs.existsSync(tempFile) && fs.statSync(tempFile).size > 0, { message: 'the WebM landed in the recordings temp folder' }).toBe(true);
  expect(before.has(fileName)).toBe(false);

  // 4. Discard and Record again are icons named by a tooltip.
  for (const [testId, name] of [['recording-discard', 'Discard'], ['recording-record-again', 'Record again']]) {
    // Moved in steps: one jump from an open tooltip's button leaves that tooltip open.
    const box = (await page.getByTestId(testId).boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 10 });
    await expect(page.getByRole('tooltip', { name })).toBeVisible();
  }

  // Save to project → moved under <project>/recordings/, Save gone, Share and Forward to worker stay.
  const save = page.getByTestId('recording-save-to-project');
  await expect(save).toBeEnabled();
  await save.click();
  await expect(save).toHaveCount(0);
  await expect(page.getByTestId('recording-share')).toBeVisible();
  await expect(page.getByTestId('recording-forward-to-worker')).toBeVisible();
  await expect(dialog).toContainText('recordings/');
  await expect.poll(() => fs.existsSync(tempFile), { message: 'gone from the temp folder' }).toBe(false);
  await expect(page.getByText('Saved to project')).toBeVisible();
  await expect(page.getByText(`recordings/${fileName}`).first()).toBeVisible();

  // 5. Share → the standard dialog, the recording (now in the project) as its file; closing it ends the flow.
  await page.getByTestId('recording-share').click();
  const shareDialog = page.getByTestId('share-to-conversation-dialog');
  await expect(shareDialog).toBeVisible();
  // A project file's first share offers to link the project to the cloud; a plain share skips it.
  const skipLink = shareDialog.getByTestId('share-skip-link');
  const chips = shareDialog.getByTestId('share-asset-chips');
  await expect(skipLink.or(chips)).toBeVisible();
  if (await skipLink.isVisible()) await skipLink.click();
  await expect(chips).toContainText(fileName);
  await shareDialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(shareDialog).toHaveCount(0);
  await expect(dialog).toHaveCount(0);
  await expect(stop).toHaveCount(0);
  await more.click();
  await expect(page.getByTestId('top-nav-more-record')).toBeEnabled();
});

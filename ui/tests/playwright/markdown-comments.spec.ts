import { existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import path from 'node:path';
import { test, expect } from '@playwright/test';
import { configuredFileEnv } from '../manual_regression/_shared/api';

// Thin smoke matching trace-gutter / workflow-annotation idiom — full
// add/read/persist/delete coverage is driven via debugMcp against a live dev stack.

/** The frontend's address, resolved as in trace-gutter.spec.ts. */
function resolveAppOrigin(): string {
  const appUrl = process.env.APP_URL ?? '';
  if (appUrl !== '') return appUrl.replace(/\/+$/, '');
  const vitePort = process.env.VITE_PORT ?? '';
  if (vitePort !== '') return `http://localhost:${vitePort}`;

  const instance = process.env.FLOW_INSTANCE?.trim() ?? '';
  if (instance !== '') {
    const configuredHome = process.env.FLOW_HOME?.trim() ?? '';
    const flowHome = configuredHome !== '' ? configuredHome : path.join(homedir(), '.flow');
    const launcherPath = path.join(flowHome, 'instances', instance, 'launcher.json');
    if (existsSync(launcherPath)) {
      const launcher = JSON.parse(readFileSync(launcherPath, 'utf8')) as { frontend_port?: number };
      if (launcher.frontend_port) return `http://localhost:${String(launcher.frontend_port)}`;
    }
  }

  const fileEnv = configuredFileEnv();
  if (fileEnv.APP_URL) return fileEnv.APP_URL.replace(/\/+$/, '');
  if (fileEnv.VITE_PORT) return `http://localhost:${fileEnv.VITE_PORT}`;

  return 'http://localhost:4098';
}

test.describe('Markdown review-mode comments', () => {
  test('app loads and exposes the markdown editor surface', async ({ page }) => {
    const file = path.join(mkdtempSync(path.join(tmpdir(), 'markdown-comments-')), 'review.md');
    writeFileSync(file, '# Markdown surface smoke\n');
    const vfsPath = encodeURI(file.replace(/\\/g, '/').replace(/^\/+/, ''));
    // The mode is named: without it the editor opens in whichever mode was used last.
    await page.goto(
      `${resolveAppOrigin()}/dock/assets/editor/markdown/vfs/compute_node-%40local/${vfsPath}?editorMode=view`,
    );

    // The document's own text: the editor's header alone also shows while a file loads or is missing.
    const body = page.locator('.ProseMirror', { hasText: 'Markdown surface smoke' });
    await body.waitFor({ state: 'visible', timeout: 15_000 });
    // The Review button shows only in developer mode; the Editor button is there for everyone.
    await expect(page.getByTestId('editor-mode-chip-editor')).toBeVisible();
  });
});

/**
 * Opening the file explorer (Files tab) does not produce 404 console errors
 * (FLOWPAD-1643). Source: opening_project_in_explorer_console_error_404.md
 */
import { test, expect } from '@playwright/test';
import { dismissSetupModal } from './helpers';
import { adjusted } from '../../adjustableTimeout';

test.describe('explorer — no 404', () => {
  test('test 1: opening the file explorer produces no 404 console errors', async ({ page }) => {
    test.setTimeout(adjusted(60_000));
    const consoleErrors: string[] = [];
    page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });

    await dismissSetupModal(page);
    await page.goto('/dock/explorer');
    await page.waitForURL(/\/dock\/explorer/, { timeout: adjusted(15_000) });

    // Wait for the mounted app shell (not static #root, which exists before
    // loadAgentApp / initSdk completes) and non-empty rendered content.
    await expect(page.locator('[data-testid="top-nav-bar"], [data-dock], main').first()).toBeVisible({
      timeout: adjusted(15_000),
    });
    await expect(page.locator('body')).toContainText(/\S/, { timeout: adjusted(15_000) });

    // The regression under test: no 404 console errors on explorer load.
    const notFound = consoleErrors.filter((e) => /\b404\b|not found/i.test(e));
    expect(notFound, notFound.join('\n')).toHaveLength(0);
  });
});

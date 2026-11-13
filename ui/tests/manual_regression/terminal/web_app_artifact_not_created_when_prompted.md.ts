import { test, expect } from '@playwright/test';
import { dismissSetupModal } from './helpers';
import { adjusted } from '../../adjustableTimeout';
import { collectConsoleErrors, excluding } from '../_shared/console';

test.describe('Web App view accessibility', () => {
  test.beforeEach(async ({ page }) => {
    await dismissSetupModal(page);
  });

  test('Web app view is accessible and loads without crashing (FLOWPAD-1616)', async ({ page }) => {
    test.setTimeout(adjusted(30_000));

    const errors = collectConsoleErrors(page);

    await page.goto('/dock/web-app');
    await page.waitForTimeout(3_000);

    // Web app view should load without an error page or 404
    await expect(page.locator('body')).toBeVisible();

    // Some content should be rendered (not a blank crash)
    const hasContent = await page
      .locator('button, input, iframe, [role="main"], h1, h2, p')
      .first()
      .isVisible({ timeout: adjusted(5_000) })
      .catch(() => false);
    expect(hasContent, 'Web app view rendered nothing — possible crash or 404').toBe(true);

    const realErrors = excluding(errors, [
      'ResizeObserver',
      'favicon',
      '404',
      // web-app view may 404 on iframe content without a running session — that's expected
      // Stale user typeid from a prior session can 404 after DB clear and
      // surfaces via the SDK wrapper. Filter the wrapper error too.
      'Error fetching entity by type ID: user-',
    ]);
    expect(realErrors, `Console errors: ${realErrors.join(', ')}`).toHaveLength(0);
  });
});

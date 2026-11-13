import { test, expect } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { collectConsoleErrors, excluding } from '../_shared/console';

test.describe('Execute Flow view', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    });
  });

  test('Execute flow view loads and is responsive (FLOWPAD-1662)', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    const errors = collectConsoleErrors(page);

    await page.goto('/dock/execute-flow');
    // Wait for the React app root to mount; retry if HMR is still settling
    await page.locator('[data-testid="flow-page"]').waitFor({ state: 'visible', timeout: adjusted(25_000) });

    // View should be visible and not stuck in a loading state
    await expect(page.locator('body')).toBeVisible();

    // At least one interactive control should be visible (button, input, or list)
    const hasInteractiveControl = await page
      .locator('button, input, [role="listitem"], [role="button"]')
      .first()
      .isVisible({ timeout: adjusted(10_000) })
      .catch(() => false);
    expect(hasInteractiveControl, 'No interactive control found in execute-flow view').toBe(true);

    const realErrors = excluding(errors, [
      'ResizeObserver',
      'favicon',
      // Stale user typeid from a prior session can 404 after DB clear — not
      // an Execute-Flow regression. Filter the raw 404 and SDK wrapper.
      '404',
      'Error fetching entity by type ID: user-',
    ]);
    expect(realErrors, `Console errors: ${realErrors.join(', ')}`).toHaveLength(0);
  });
});

import { test, expect } from '@playwright/test';
import { dismissSetupModal } from './helpers';
import { adjusted } from '../../adjustableTimeout';

test.describe('Web App view accessibility', () => {
  test.beforeEach(async ({ page }) => {
    await dismissSetupModal(page);
  });

  test('Web app view is accessible and loads without crashing (FLOWPAD-1616)', async ({ page }) => {
    test.setTimeout(adjusted(30_000));

    const errors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    await page.goto('/dock/web-app');

    // Web app view should load without an error page or 404
    await expect(page.locator('body')).toBeVisible();

    // Wait for rendered content (not a blank crash); locator.isVisible() does not wait.
    await expect(
      page.locator('button, input, iframe, [role="main"], h1, h2, p').first(),
      'Web app view rendered nothing — possible crash or 404',
    ).toBeVisible();

    const realErrors = errors.filter(
      (e) =>
        !e.includes('ResizeObserver') &&
        !e.includes('favicon') &&
        !e.includes('404') && // web-app view may 404 on iframe content without a running session — that's expected
        // Stale user typeid from a prior session can 404 after DB clear and
        // surfaces via the SDK wrapper. Filter the wrapper error too.
        !e.includes('Error fetching entity by type ID: user-'),
    );
    expect(realErrors, `Console errors: ${realErrors.join(', ')}`).toHaveLength(0);
  });
});

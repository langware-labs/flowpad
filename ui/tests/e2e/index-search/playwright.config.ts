import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { runOutputDir } from '../../playwrightOutputDir';

/**
 * Playwright config for index-search E2E scenarios.
 *
 * Covers: scan, index, search, asset browser, search filters.
 * Assumes backend + frontend are already running.
 *
 * Run all:
 *   npx playwright test --config ui/tests/e2e/index-search/playwright.config.ts
 *
 * Run single file:
 *   npx playwright test --config ui/tests/e2e/index-search/playwright.config.ts scan_records_viewer.md.ts
 */
export default defineConfig({
  testDir: '.',
  outputDir: runOutputDir(),
  testMatch: '*.md.ts',
  timeout: adjusted(90_000),
  expect: { timeout: adjusted(15_000) },
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${process.env.VITE_PORT || '4097'}`,
    headless: true,
    trace: 'retain-on-first-failure',
    launchOptions: { slowMo: 50 },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
});

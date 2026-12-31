import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { runOutputDir } from '../../playwrightOutputDir';

/**
 * Subagent substreams (FLOWPAD-2352), on the real `claude` CLI and the machine's own Claude login:
 * not run by CI. Drives a disposable instance_ctl instance, never the user's main dev backend.
 * Assumes it is already launched (`scripts/instance_ctl.sh launch <name>`); read the ports from
 * `.env.<name>.local`.
 *
 * Run:
 *   SS_FE_PORT=5002 SS_BE_PORT=6002 npx playwright test --config ui/tests/e2e/subagent-substreams/playwright.config.ts
 */
export default defineConfig({
  testDir: '.',
  outputDir: runOutputDir(),
  testMatch: '*.spec.ts',
  timeout: adjusted(90_000),
  expect: { timeout: adjusted(20_000) },
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${process.env.SS_FE_PORT || '5002'}`,
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

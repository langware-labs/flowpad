import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';

/**
 * Subagent substreams (FLOWPAD-2352). Needs a disposable backend from `start_backend.py`
 * (its `claude` is scripted) and a dev frontend pointed at it.
 *
 *   python tests/e2e/subagent-substreams/start_backend.py --flow-home <empty dir> --be-port 6111
 *   LOCAL_SERVER_PORT=6111 VITE_PORT=5011 npm run dev
 *   SS_BE_PORT=6111 SS_FE_PORT=5011 npx playwright test --config=tests/e2e/subagent-substreams/playwright.config.ts
 */
export default defineConfig({
  testDir: '.',
  testMatch: '*.spec.ts',
  timeout: adjusted(90_000),
  expect: { timeout: adjusted(20_000) },
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${process.env.SS_FE_PORT || '5011'}`,
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

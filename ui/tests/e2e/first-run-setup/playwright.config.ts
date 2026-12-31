import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { runOutputDir } from '../../playwrightOutputDir';

/**
 * Playwright config for the **first-run setup** browser scenario.
 *
 * Needs a backend that has NEVER had a tab open — a fresh database — and that
 * was started WITHOUT `FLOWPAD_SKIP_FIRST_RUN_SETUP=true`, with no funded LLM
 * source (a funded box runs first-run setup silently), and with Claude Code set
 * aside from `PATH` / login shell (the popup opens only when a tool is missing).
 * CI resets the backend onto a new database for exactly this (`.github/actions/e2e-tests/action.yml`).
 * Note: `scripts/instance_ctl.sh` defaults `FLOWPAD_SKIP_FIRST_RUN_SETUP=true` and
 * triggers hub login, so running against a disposable instance requires passing
 * `FLOWPAD_SKIP_FIRST_RUN_SETUP=false` with an unfunded environment and `claude` off `PATH`.
 *
 * Run:
 *   SETUP_FE_PORT=5001 npx playwright test --config ui/tests/e2e/first-run-setup/playwright.config.ts
 */
export default defineConfig({
  testDir: '.',
  outputDir: runOutputDir(),
  testMatch: '*.spec.ts',
  timeout: adjusted(120_000),
  expect: { timeout: adjusted(20_000) },
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${process.env.SETUP_FE_PORT || '5001'}`,
    headless: true,
    trace: 'retain-on-first-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

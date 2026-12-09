import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';

/**
 * Playwright config for **Flowpad profiles** (several accounts on one machine).
 *
 * The suite starts its own throwaway default profile — a temp home and a temp `~/.flow`, instance
 * `prod` on its own port — and the profiles it adds; the machine's real Flowpad is never touched.
 * It needs a built UI in `flow_sdk/server/static` (the backends serve it) and the local hub.
 *
 * Run (from `ui/`):
 *   npx playwright test --config tests/e2e/profiles/playwright.config.ts
 */
export default defineConfig({
  testDir: '.',
  testMatch: '*.spec.ts',
  timeout: adjusted(120_000),
  expect: { timeout: adjusted(20_000) },
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: 'list',
  use: { headless: true, trace: 'retain-on-first-failure' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { runOutputDir } from '../../playwrightOutputDir';
import { BE_PORT, DANA, FE_PORT, HUB } from './_rig';

const ui = (fe: string, be: string) => ({
  command: `npx vite --port ${fe} --strictPort`,
  cwd: '../../..',
  env: { VITE_API_URL: `http://localhost:${be}`, LOCAL_SERVER_PORT: be },
  port: Number(fe),
});

/**
 * A project that has a plugin: made, checked, released, withdrawn, in a real browser.
 *
 * Needs no instance and no hub. The suite starts a backend of its own (stand-in agents, its own home folder,
 * bare repositories on this disk for GitHub) and its own dev server:
 *
 *   cd ui && npx playwright test --config tests/e2e/plugin/playwright.config.ts
 *
 * `dana.spec.ts` (install, use, update) needs a local test hub and skips without one: PLUG_HUB_URL=http://localhost:8093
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
    baseURL: `http://localhost:${FE_PORT}`,
    headless: true,
    trace: 'retain-on-first-failure',
  },
  webServer: HUB ? [ui(FE_PORT, BE_PORT), ui(DANA.fe, DANA.be)] : ui(FE_PORT, BE_PORT),
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

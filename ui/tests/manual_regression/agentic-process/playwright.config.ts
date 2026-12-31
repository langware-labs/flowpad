import { defineConfig, devices } from '@playwright/test';
import { adjusted } from '../../adjustableTimeout';
import { runOutputDir } from '../../playwrightOutputDir';

export default defineConfig({
  testDir: '.',
  outputDir: runOutputDir(),
  testMatch: '*.md.ts',
  globalSetup: '../_shared/claude-launch-seed.global.ts',
  timeout: adjusted(60_000),
  expect: { timeout: adjusted(20_000) },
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
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});

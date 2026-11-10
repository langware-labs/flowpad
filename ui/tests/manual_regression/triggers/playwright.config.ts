/**
 * Playwright config for Triggers view regression tests.
 *
 * Tests cover both hook triggers and schedule triggers in the unified Triggers view.
 * Assumes the backend + frontend are already running.
 *
 * Run:
 *   VITE_PORT=4097 npx playwright test --config ui/tests/manual_regression/triggers/playwright.config.ts
 */
export { default } from '../general/playwright.config';

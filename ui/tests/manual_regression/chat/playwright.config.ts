/**
 * Playwright config for manual regression chat tests.
 *
 * These tests target the micro-apps graph UI (HomeLanding / shell terminal).
 * They assume the backend + frontend are already running.
 *
 * Run:
 *   npx playwright test --config flowpad/ui/tests/manual_regression/chat/playwright.config.ts
 */
export { default } from '../general/playwright.config';

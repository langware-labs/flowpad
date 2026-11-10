/**
 * Playwright config for manual regression terminal/shell tests.
 *
 * These tests target the Shell / TabbedTerminal view (xterm.js PTY terminals).
 * They assume the backend + frontend are already running.
 *
 * Run:
 *   npx playwright test --config flowpad/ui/tests/manual_regression/terminal/playwright.config.ts
 */
export { default } from '../general/playwright.config';

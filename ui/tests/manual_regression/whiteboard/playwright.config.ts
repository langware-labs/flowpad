import base from '../general/playwright.config';

/**
 * Playwright config for manual regression whiteboard tests.
 *
 * These tests target the whiteboard editor + wiki resolver. They assume
 * the backend + frontend are already running and that the new whiteboard
 * code is loaded (WhiteboardAssetEditor, wiki_router, Whiteboard Entity).
 *
 * Run:
 *   cd ui && VITE_PORT=$VITE_PORT npx playwright test \
 *     --config tests/manual_regression/whiteboard/playwright.config.ts
 */
export default {
  ...base,
  use: { ...base.use, baseURL: `http://localhost:${process.env.VITE_PORT || '4098'}` },
};

import { apiOrigin } from '../_shared/api';
import base from '../general/playwright.config';

// Propagate the shared instance-aware backend origin to Playwright workers.
process.env.API_URL ||= apiOrigin();

/**
 * Playwright config for record search tests.
 *
 * Tests cover the home compact search bar and the full search view (/dock/search).
 * Assumes backend + frontend are already running.
 *
 * Run:
 *   npx playwright test --config ui/tests/manual_regression/search/playwright.config.ts
 */
export default base;

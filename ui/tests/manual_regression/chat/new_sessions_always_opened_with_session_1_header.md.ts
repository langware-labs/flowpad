/**
 * Adding a second terminal tab shows a correctly incremented tab name
 * (FLOWPAD-1645). Source: new_sessions_always_opened_with_session_1_header.md
 *
 * Read the tab labels directly off each `tab-shell-*` element rather than via
 * the active-tab helper: the new tab's active state can lag a frame behind its
 * DOM insertion, and the invariant under test is "the two tabs have distinct
 * (incremented) names", not "the active tab's name".
 */
import { test, expect } from '@playwright/test';
import { apiContext } from '../_shared/api';
import { dismissSetupModal } from './helpers';
import { gotoShell, addTerminalTab } from '../terminal/helpers';
import { adjusted } from '../../adjustableTimeout';

/**
 * Close all visible tabs on the shared backend so TabStrip stays in normal
 * density (>=64px/chip) and renders inline title spans rather than degrading
 * to icon-only chips when earlier specs leave 16+ tabs open.
 */
async function closeAllVisibleTabs(): Promise<void> {
  const api = await apiContext();
  try {
    const res = await api.get('/api/v1/graph/tab/list_all');
    if (!res.ok()) return;
    const body = (await res.json()) as { data?: { tabs?: Array<{ id?: string }> } };
    const tabIds = (body.data?.tabs ?? []).map((t) => t.id).filter((id): id is string => !!id);
    if (tabIds.length > 0) {
      await api.post('/api/v1/graph/tab/close_many', { data: { tab_ids: tabIds } });
    }
  } finally {
    await api.dispose();
  }
}

async function tabNames(page: import('@playwright/test').Page): Promise<string[]> {
  // The tab is a <div> whose FIRST <span> is a decorative active-indicator bar
  // (empty text); the label lives in a later <span>. Read the first span that
  // actually has text rather than `querySelector('span')` (which grabs the
  // empty indicator and gets filtered out, yielding an empty list).
  return page.locator('[data-testid^="tab-shell|"]').evaluateAll((els) =>
    els
      .map((e) =>
        [...e.querySelectorAll('span')].map((s) => (s.textContent || '').trim()).find(Boolean) || '',
      )
      .filter(Boolean),
  );
}

test.describe('incremented tab names', () => {
  test('test 1: second terminal tab name increments (distinct from the first)', async ({ page }) => {
    test.setTimeout(adjusted(60_000));
    await closeAllVisibleTabs();
    try {
      await dismissSetupModal(page);
      await gotoShell(page);

      const before = await tabNames(page);
      expect(before.length).toBeGreaterThanOrEqual(1);
      const firstName = before[0];

      const tabsBefore = await page.locator('[data-testid^="tab-shell|"]').count();
      await addTerminalTab(page);
      await expect(page.locator('[data-testid^="tab-shell|"]')).toHaveCount(tabsBefore + 1, { timeout: adjusted(15_000) });

      // The new tab gets its own, incremented name (e.g. "Tab 1" + "Tab 2"): distinct from every tab
      // already open.
      await expect(async () => {
        const names = await tabNames(page);
        expect(names.length).toBe(before.length + 1);
        const added = [...names];
        for (const n of before) if (added.includes(n)) added.splice(added.indexOf(n), 1);
        expect(added).toHaveLength(1);
        expect(before).not.toContain(added[0]); // a fresh name, not a copy of an open tab's
        expect(names.filter((n) => n === firstName).length).toBe(1); // first not duplicated
      }).toPass({ timeout: adjusted(10_000) });
    } finally {
      await closeAllVisibleTabs();
    }
  });
});

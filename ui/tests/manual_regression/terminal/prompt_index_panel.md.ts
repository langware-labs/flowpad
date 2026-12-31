/**
 * Regression tests: Prompt Index Panel (Unified Side Window)
 *
 * Feature: A TextQuote icon in the TerminalBottomRibbon (agentic process terminals only)
 * opens a Prompts tab in the unified side window listing merged prompts from annotation elements
 * (kind==='prompt') and UserMessage trace events, deduped and sorted by timestamp.
 *
 * Key files:
 *   ui/src/components/terminal/interactive-terminal/side-windows/PromptIndexPanel.tsx
 *   ui/src/components/terminal/interactive-terminal/side-windows/SideWindow.tsx
 *   ui/src/components/terminal/interactive-terminal/TerminalBottomRibbon.tsx
 *   ui/src/components/terminal/interactive-terminal/InteractiveTerminal.tsx
 *
 * Implementation notes:
 *   - Side window container: .w-80.flex-col.border-s (SideWindow)
 *   - Tab strip: first .border-b inside the side window
 *   - Prompts tab × close button: button[aria-label="Close Prompts"]
 *   - PromptIndexPanel inner header has NO close button — closing is via tab strip ×
 *   - Ribbon button order (Advanced): 0=Context, 1=Git, 2=Prompts,
 *     3=Analysis, 4=SkillsAgents, 5=Files, 6=Dir, 7=Queue, 8=Prompt Library button
 *   - Buttons have NO title attribute — they use tooltips on hover
 *   - Prompt count badge is a lime pill on the Prompts button (index 2)
 *
 * Tests 1–4 and 10 are fully automatable (no live Claude needed).
 * Tests 5–9, 11–12 require live Claude data or visual inspection.
 */
import { test, expect } from '@playwright/test';
import {
  RIBBON_TABS,
  activePanel,
  dismissSetupModal,
  ensureAdvancedView,
  ensureSideTabClosed,
  ensureSideTabOpen,
  getSideWindow,
  skipIfPtyExhausted,
  startClaudeSession,
} from './helpers';
import { apiBase } from '../_shared/api';
import { withViewMode } from '../_shared/view-mode';
import { adjusted } from '../../adjustableTimeout';

const API_URL = apiBase();

/**
 * Cache the agentic process URL after the first successful navigation.
 * Reusing it avoids repeated new_terminal round-trips (each of which creates
 * a new shell entity and can land on a freshly-starting Claude instance that
 * takes >60s before the ribbon appears).
 */
let cachedAgenticUrl: string | null = null;

/**
 * Navigate to a shell and ensure we end up on an agentic process URL.
 */
async function gotoAgenticProcess(page: import('@playwright/test').Page) {
  const panel = activePanel(page);
  const ribbon = panel.locator(RIBBON_TABS);

  // Fast path: reuse the URL from the first successful navigation in this run.
  if (cachedAgenticUrl) {
    await page.goto(withViewMode(cachedAgenticUrl, 'advanced'));
    await page.locator('[data-testid="terminal-panels"]').waitFor({ state: 'visible', timeout: adjusted(15_000) });
    await ensureAdvancedView(page);
    // waitFor, not isVisible: isVisible ignores its timeout, and the ribbon mounts only once the session has opened.
    const visible = await ribbon.waitFor({ state: 'visible', timeout: adjusted(10_000) }).then(
      () => true,
      () => false,
    );
    if (visible) return;
    // Cached process is gone — fall through to full navigation.
  }

  await page.goto(withViewMode('/dock/shell/new_terminal', 'advanced'));

  const skip = page.getByRole('button', { name: 'Skip' });
  if (await skip.isVisible({ timeout: adjusted(2_000) }).catch(() => false)) await skip.click();

  try {
    await page.waitForURL(/\/dock\/shell\/(shell-|agentic_process-)/, { timeout: adjusted(60_000) });

    if (!page.url().includes('agentic_process-')) {
      await page.locator('[data-testid="terminal-panels"]').waitFor({ state: 'visible', timeout: adjusted(30_000) });
      await startClaudeSession(page);
      await page.waitForURL(/\/dock\/shell\/agentic_process-(?!new)/, { timeout: adjusted(60_000) });
    }

    // The ribbon + side-window panels only exist in Advanced view; the backend
    // pref now wins over the localStorage seed, so flip to Advanced at runtime.
    await ensureAdvancedView(page);

    // Wait for the ribbon to be visible (can take >8s on a fresh process).
    await expect(ribbon).toBeVisible({ timeout: adjusted(60_000) });
  } catch (e) {
    // Host out of PTY devices → no live process/ribbon. Sanctioned live-env skip.
    await skipIfPtyExhausted(page);
    throw e;
  }

  // The ribbon/toolbar re-renders continuously while the worker initializes
  // (status updates via useSyncExternalStore) — a click issued mid-churn keeps
  // re-resolving a detaching button and can retry until the test cap. Let it
  // settle before callers drive the buttons (same settle as _ap_helpers).
  await page.waitForTimeout(3_000);

  // Cache URL for subsequent tests in this run.
  cachedAgenticUrl = page.url();
}

/** Ribbon positions (TerminalBottomRibbon: sideTabsAt('ribbon') — Prompts, Files, Dir, Queue). */
const PROMPTS = 0;
const FILES = 1;

test.describe('Prompt Index Panel', () => {
  test.beforeEach(async ({ page }) => {
    await dismissSetupModal(page);
  });

  // ---------------------------------------------------------------------------
  // test 1: Prompt icon appears in agentic process terminal ribbon
  // ---------------------------------------------------------------------------
  test('prompt index icon appears in agentic process terminal ribbon', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    await gotoAgenticProcess(page);

    // (text=/running|idle/i is unreliable: may match a visibility:hidden tooltip element)
    const panel = activePanel(page);
    const ribbonLoc = panel.locator(RIBBON_TABS);
    await expect(ribbonLoc).toBeVisible({ timeout: adjusted(15_000) });

    // Prompts(0), Files(1), Dir(2), Queue(3) — since 17a3e3420 the ribbon carries only these;
    // Git and the Prompt Library left it, Context/Analysis/Skills moved to the session menu.
    await expect(ribbonLoc.locator('button').nth(PROMPTS)).toBeVisible({ timeout: adjusted(15_000) });

    // Validate all 4 ribbon side-tab buttons are present.
    await expect(ribbonLoc.locator('button')).toHaveCount(4, { timeout: adjusted(5_000) });

    // Files button should also be visible
    await expect(ribbonLoc.locator('button').nth(FILES)).toBeVisible({ timeout: adjusted(5_000) });
  });

  // ---------------------------------------------------------------------------
  // test 2: Prompt panel opens as a tab in the side window
  // ---------------------------------------------------------------------------
  test('prompt panel opens as a tab in the side window', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    await gotoAgenticProcess(page);

    const panel = activePanel(page);
    await ensureSideTabOpen(page, PROMPTS, 'Prompts');

    // Side window should appear
    const sideWindow = getSideWindow(page);
    await expect(sideWindow).toBeVisible({ timeout: adjusted(5_000) });

    // Tab strip shows "Prompts" tab with × close button
    const tabStrip = sideWindow.locator('.border-b').first();
    await expect(tabStrip.getByText('Prompts')).toBeVisible({ timeout: adjusted(5_000) });
    await expect(activePanel(page).locator('button[aria-label="Close Prompts"]')).toBeVisible({
      timeout: adjusted(5_000),
    });

    // Inner panel header shows "Prompts (" with NO close button
    const panelHeader = sideWindow.locator('.flex-1').getByText(/Prompts \(/);
    await expect(panelHeader).toBeVisible({ timeout: adjusted(5_000) });

    // Either "No prompts yet" or a list of prompt items
    const emptyMsg = page.getByText('No prompts yet');
    const hasEmpty = await emptyMsg.isVisible({ timeout: adjusted(3_000) }).catch(() => false);
    if (!hasEmpty) {
      // Panel has prompts — verify at least one item is rendered
      const promptItem = sideWindow.locator('.cursor-pointer').first();
      await expect(promptItem).toBeVisible({ timeout: adjusted(5_000) });
    }
  });

  // ---------------------------------------------------------------------------
  // test 3: Prompt tab closes via × in the tab strip
  // ---------------------------------------------------------------------------
  test('prompt tab closes via the × close button in the tab strip', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    await gotoAgenticProcess(page);

    // Open the panel
    const panel = activePanel(page);
    await ensureSideTabOpen(page, PROMPTS, 'Prompts');

    const sideWindow = getSideWindow(page);
    await expect(sideWindow).toBeVisible({ timeout: adjusted(5_000) });

    // Close via tab strip ×
    await activePanel(page).locator('button[aria-label="Close Prompts"]').click();

    // Side window should disappear (no tabs remain)
    await expect(sideWindow).not.toBeVisible({ timeout: adjusted(5_000) });
  });

  // ---------------------------------------------------------------------------
  // test 4: Clicking ribbon button when Prompts is already active does NOT close the panel
  // ---------------------------------------------------------------------------
  test('clicking ribbon button toggles the Prompts tab — second click closes it', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    await gotoAgenticProcess(page);

    const panel = activePanel(page);
    await ensureSideTabClosed(page, 'Prompts');
    const promptsBtn = panel.locator(`${RIBBON_TABS} button`).nth(PROMPTS);

    // First click — opens
    await promptsBtn.click();
    const sideWindow = getSideWindow(page);
    await expect(sideWindow).toBeVisible({ timeout: adjusted(5_000) });

    // Second click — closes (toggle: active tab is closed when its button is clicked again)
    await promptsBtn.click();
    await expect(sideWindow).not.toBeVisible({ timeout: adjusted(5_000) });

    // Third click — re-opens
    await promptsBtn.click();
    await expect(sideWindow).toBeVisible({ timeout: adjusted(5_000) });

    // Close via tab strip × to clean up
    await activePanel(page).locator('button[aria-label="Close Prompts"]').click();
    await expect(sideWindow).not.toBeVisible({ timeout: adjusted(5_000) });
  });

  // ---------------------------------------------------------------------------
  // test 10: Prompt icon is absent for plain shell terminals (no process)
  // ---------------------------------------------------------------------------
  test('prompt icon is absent in plain shell terminal (no agentic process)', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    const bootstrap = await page.request.get(`${API_URL}/api/v1/graph/bootstrap`);
    expect(bootstrap.status()).toBe(200);
    const projectId = (await bootstrap.json())?.data?.default_project?.id as string | undefined;
    expect(projectId, 'plain-shell fixture requires the default project').toBeTruthy();

    const created = await page.request.post(`${API_URL}/api/v1/graph/shell`, {
      data: { project_id: projectId },
    });
    expect(created.status()).toBe(200);
    const shellId = (await created.json())?.data?.id as string | undefined;
    expect(shellId, 'plain-shell fixture creation failed').toBeTruthy();

    try {
      await page.goto(`/dock/shell/shell-${shellId}?viewMode=advanced`);
      await page.locator('[data-testid="terminal-panels"]').waitFor({ state: 'visible', timeout: adjusted(10_000) });
      await page.waitForTimeout(2_000);

      // On plain shell: ribbon ([data-testid="terminal-ribbon-tabs"]) must not be visible.
      const panel = activePanel(page);
      const ribbonLoc = panel.locator(RIBBON_TABS);
      await expect(ribbonLoc).not.toBeVisible({ timeout: adjusted(3_000) });
      await expect(page).toHaveURL(new RegExp(`/dock/shell/shell-${shellId}`));
    } finally {
      await page.goto('/');
      await page.request.post(`${API_URL}/api/v1/graph/shell/${shellId}/close`);
    }
  });

  // ---------------------------------------------------------------------------
  // test 12: Multiple panels are tabs in the same side window (not side-by-side)
  // ---------------------------------------------------------------------------
  test('Files and Prompts panels coexist as tabs in the same side window', async ({ page }) => {
    test.setTimeout(adjusted(60_000));

    await gotoAgenticProcess(page);

    const panel = activePanel(page);
    const ribbonLoc = panel.locator(RIBBON_TABS);

    // Open Files
    await ribbonLoc.locator('button').nth(FILES).click();
    const sideWindow = getSideWindow(page);
    await expect(sideWindow).toBeVisible({ timeout: adjusted(5_000) });
    // Use tab strip + exact match to avoid strict-mode violation (other elements contain 'Files')
    const tabStrip = sideWindow.locator('.border-b').first();
    await expect(tabStrip.getByText('Files', { exact: true })).toBeVisible({ timeout: adjusted(3_000) });

    // Open Prompts — should add to the same side window
    await ribbonLoc.locator('button').nth(PROMPTS).click();
    await expect(tabStrip.getByText('Prompts', { exact: true })).toBeVisible({ timeout: adjusted(3_000) });

    // Both tabs should be in the same tab strip
    await expect(tabStrip.getByText('Files', { exact: true })).toBeVisible();
    await expect(tabStrip.getByText('Prompts', { exact: true })).toBeVisible();

    // Only ONE side window should exist (panels share a single 320px container, not stacked)
    await expect(getSideWindow(page)).toHaveCount(1);

    // Switch to Files tab
    await tabStrip.getByText('Files', { exact: true }).click();

    // Close both tabs sequentially — side window disappears. The tab list lives
    // in the URL (?sideWindows=…), so each Close navigates; fire them back-to-back
    // and the second close closes over the stale pre-nav list (last-writer-wins
    // leaves one tab open). Wait for the first tab to drop before the second click.
    await activePanel(page).locator('button[aria-label="Close Files"]').click();
    await expect(tabStrip.getByText('Files', { exact: true })).not.toBeVisible({ timeout: adjusted(3_000) });
    await activePanel(page).locator('button[aria-label="Close Prompts"]').click();
    await expect(sideWindow).not.toBeVisible({ timeout: adjusted(5_000) });
  });
});

/**
 * Regression test: process with visible=false is still recovered when navigating to its shell URL.
 *
 * Root cause (fixed 2026-03-22): loadShell queried only visible=true processes.
 * A process with visible=false was invisible to the loader → no redirect to agentic_process URL
 * → CurrentProcessTypeId set to null → session lost.
 *
 * Fix: query all processes (no visible filter); shell path redirects to linkedProcess URL unconditionally.
 *
 * Note: the agentic process has its own dedicated PTY shell (shell_id on the process entity),
 * separate from the user's original interactive shell. We navigate to the process's shell URL.
 */
import { test, expect } from '@playwright/test';
import { apiBase, dismissSetupModal, fetchProcess, gotoNewShell, startClaude, waitForRunningSession } from './_ap_helpers';
import { adjusted } from '../../adjustableTimeout';

// Cold-nav redirect now works even for a non-visible process: the backend
// reverse lookup (AgenticProcess.getByShellId → terminals/get_by_shell_id) is
// visibility-agnostic, so routePlainShellPointer redirects /dock/shell/shell-X
// to /dock/shell/agentic_process-Y on a fresh navigation regardless of the
// PATCH visible=false push. (Fix per Debug #17.)
test('agentic process with visible=false is recovered when navigating to shell URL', async ({ page }) => {
  test.setTimeout(adjusted(60_000));
  const errors: string[] = [];
  page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });
  page.on('pageerror', err => errors.push(err.message));

  await dismissSetupModal(page);

  // Step 1: navigate to new terminal
  await gotoNewShell(page);

  // Step 2: start Claude via the always-present "+" tab-opener menu.
  await startClaude(page);

  const processUrlMatch = page.url().match(/agentic_process-([\w-]+)/);
  if (!processUrlMatch) throw new Error('Could not capture process ID');
  const processId = processUrlMatch[1];

  // Step 3: fetch the process's own shell_id
  // The tab opens before its worker starts, and that start is what sets shell_id.
  await waitForRunningSession(page, apiBase(), processId);
  const process = await fetchProcess(page, apiBase(), processId);
  const shellId = process.shell_id as string | null;
  if (!shellId) throw new Error(`Process ${processId} has no shell_id`);

  // Step 4: set visible=false via API (simulates the bug scenario)
  const patchRes = await page.evaluate(
    async ({ base, id }) => {
      const res = await fetch(`${base}/api/v1/graph/agentic_process/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ visible: false }),
      });
      return res.status;
    },
    { base: apiBase(), id: processId },
  );
  expect(patchRes).toBe(200);

  // Step 5: navigate directly to the process's shell URL
  await page.goto(`/dock/shell/shell-${shellId}`);

  // Step 6: loader must redirect to agentic_process URL (process recovered despite visible=false)
  await page.waitForURL(/\/dock\/shell\/agentic_process-/, { timeout: adjusted(30_000) });
  expect(page.url()).toContain(processId);

  // Step 7: terminal is live
  await page.locator('[data-testid="terminal-panels"]').waitFor({ state: 'visible', timeout: adjusted(20_000) });
  await page.locator('[data-testid="terminal-panel"][data-active="true"] .xterm-rows')
    .first()
    .waitFor({ state: 'attached', timeout: adjusted(10_000) });

  const criticalErrors = errors.filter(e =>
    !e.includes('favicon') && !e.includes('ResizeObserver') && !e.includes('net::ERR_')
  );
  expect(criticalErrors).toHaveLength(0);
});

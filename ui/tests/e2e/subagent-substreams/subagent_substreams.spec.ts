/**
 * Subagent output shows in its own substream, not in the main chat (FLOWPAD-2352).
 *
 * The scripted `claude` runs two subagents and one nested inside the first, then holds until
 * the release file exists.
 */
import { existsSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';

const BE = `http://localhost:${process.env.SS_BE_PORT || '6111'}`;
const GRAPH = `${BE}/api/v1/graph`;

let projectId = '';

async function post(url: string, body: unknown): Promise<{ status?: string; data?: { id?: string } }> {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20_000),
  });
  return response.json();
}

test.beforeAll(async () => {
  const stamp = Date.now();
  const created = await post(`${GRAPH}/project`, { type: 'project', name: `ss-e2e-${stamp}` });
  projectId = created.data?.id ?? '';
  if (!projectId) throw new Error(`project create failed: ${JSON.stringify(created).slice(0, 200)}`);
  const agent = await post(`${GRAPH}/project/${projectId}/agent`, {
    type: 'agent',
    name: `Helper ${stamp}`,
    title: `Helper ${stamp}`,
    auto_launch: true,
  });
  if (agent.status !== 'SUCCESS') throw new Error(`agent create failed: ${JSON.stringify(agent).slice(0, 300)}`);
});

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('llm-setup-modal-seen', 'true'));
});

test('each subagent streams on its own, listed under the composer', async ({ page }) => {
  const release = join(tmpdir(), `ss-release-${Date.now()}`).replace(/\\/g, '/');
  if (existsSync(release)) rmSync(release);

  await page.goto(`/dock/project/${projectId}`);
  await expect(page).toHaveURL(/\/dock\/(shell|vibe)\/agentic_process-[0-9a-f-]+/);
  const panel = page.getByTestId('flow-page').getByTestId('entity-execution-panel');
  const composer = panel.getByTestId('entity-execution-input');
  await expect(composer).toBeEnabled();
  await composer.fill(`Find why the login test fails. release=${release}`);
  await composer.press('Enter');

  // Main chat: one launch row per subagent the main agent started, none of their output.
  const launches = panel.getByTestId('subagent-launch');
  await expect(launches).toHaveText([/Launched subagent.*Debug login test/, /Launched subagent.*Check the docs/]);
  await expect(panel.getByText('MAIN: sending two subagents')).toBeVisible();
  await expect(panel.getByText('DEBUG: running the failing test first')).toHaveCount(0);
  await expect(panel.getByText('NESTED: looking for every token')).toHaveCount(0);

  // The list: flat, every subagent (the nested one too), each with its activity line.
  const entries = panel.getByTestId('subagent-entry');
  await expect(entries).toHaveText([/Debug login test/, /Check the docs/, /Search token usage/]);
  await expect(entries.getByTestId('chat-activity-line')).toHaveCount(3);

  // One subagent: only its own output.
  await entries.filter({ hasText: 'Debug login test' }).click();
  await expect(panel.getByTestId('subagent-header')).toContainText('Debug login test');
  await expect(panel.getByText('DEBUG: running the failing test first')).toBeVisible();
  await expect(panel.getByText('MAIN: sending two subagents')).toHaveCount(0);
  await expect(panel.getByText('NESTED: looking for every token')).toHaveCount(0);
  await expect(launches).toHaveText([/Launched subagent.*Search token usage/]);

  await entries.filter({ hasText: 'Search token usage' }).click();
  await expect(panel.getByTestId('subagent-header')).toContainText('Search token usage');
  await expect(panel.getByText('NESTED: looking for every token')).toBeVisible();
  await expect(panel.getByText('DEBUG: running the failing test first')).toHaveCount(0);

  await panel.getByTestId('subagent-back').click();
  await expect(panel.getByText('MAIN: sending two subagents')).toBeVisible();
  await expect(panel.getByText('NESTED: looking for every token')).toHaveCount(0);

  writeFileSync(release, 'go');
  await expect(panel.getByText('MAIN: the fixture is stale and the docs are current')).toBeVisible();
  await expect(entries).toHaveText([/Done.*Stale token fixture/, /Done.*Docs are current/, /Done.*Six places/]);
});

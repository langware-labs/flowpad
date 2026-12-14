/**
 * Subagent output shows in its own substream, not in the main chat (FLOWPAD-2352).
 *
 * Runs the real `claude` CLI on the machine's own Claude login, so it is not part of CI. The main
 * agent starts two subagents in parallel; each begins every message with its own tag, so the
 * main chat and each subagent's stream can be told apart.
 */
import { expect, test } from '@playwright/test';
import { graphCall, skipLlmSetup } from '../../manual_regression/_shared/conversation';
import { withViewMode } from '../../manual_regression/_shared/view-mode';

const BE = `http://localhost:${process.env.SS_BE_PORT || '6002'}`;

const PROMPT =
  'Start two subagents in parallel and wait for both. Do not do the work yourself. ' +
  'Subagent "Count files": begin every message with COUNT:, list the files in the current folder and say how many there are. ' +
  'Subagent "Spell word": begin every message with SPELL:, do these steps one at a time and before each step say in one ' +
  'short sentence what you are about to do: 1) use a shell command to print the word PINEAPPLE, 2) use a shell command ' +
  'to count its letters, 3) report the word and its length. ' +
  'When both are done, reply with one line starting with FINISHED: and both answers. Never write COUNT: or SPELL: yourself.';

let projectId = '';

/** A project of its own: only its first visit launches the agent's session. */
test.beforeEach(async ({ page, playwright }) => {
  const api = await playwright.request.newContext({ baseURL: BE });
  const stamp = `${Date.now()}`;
  const project = await graphCall<{ id: string }>(api, 'post', '/graph/project', { type: 'project', name: `ss-e2e-${stamp}` });
  projectId = project.id;
  await graphCall(api, 'post', `/graph/project/${projectId}/agent`, {
    type: 'agent',
    name: `Helper ${stamp}`,
    title: `Helper ${stamp}`,
    auto_launch: true,
  });
  await api.dispose();
  await skipLlmSetup(page);
});

/** Each mode that shows a chat, and the pane it shows it in. */
const CHATS = { vibe: 'entity-execution-panel', standard: 'simple-chat-pane' } as const;

for (const mode of ['vibe', 'standard'] as const) {
  test(`each subagent streams on its own, listed under the composer (${mode})`, async ({ page }) => {
    await page.goto(`/dock/project/${projectId}`);
    await expect(page).toHaveURL(/\/dock\/(shell|vibe)\/agentic_process-[0-9a-f-]+/);
    if (mode === 'standard') {
      const session = /agentic_process-[0-9a-f-]+/.exec(page.url())![0];
      await page.goto(withViewMode(`/dock/shell/${session}`, mode));
    }
    await expect(page.locator('html')).toHaveAttribute('data-view', mode);
    const panel = page.locator(`[data-testid="${CHATS[mode]}"]:visible`);
    // Standard mode's composer sits beside its pane, not inside it.
    const composer = page.locator('[data-testid="entity-execution-input"]:visible');
    await expect(composer).toBeEnabled();
    await composer.fill(PROMPT);
    await composer.press('Enter');

    const answers = panel.locator('[data-testid="execution-message"][data-role="assistant"]');
    const launches = panel.getByTestId('subagent-launch');
    const entries = panel.getByTestId('subagent-entry');
    const spell = entries.filter({ hasText: 'Spell word' });

    // The list under the composer: both subagents.
    await expect(entries).toHaveCount(2);
    await expect(entries.filter({ hasText: 'Count files' })).toHaveCount(1);
    await expect(spell).toHaveCount(1);

    // One subagent, opened while it works: its own output streams in, nothing of the other's.
    await spell.click();
    await expect(panel.getByTestId('subagent-header')).toContainText('Spell word');
    await expect(answers.filter({ hasText: 'SPELL:' }).first()).toBeVisible();
    await expect(answers.filter({ hasText: 'COUNT:' })).toHaveCount(0);
    await expect(launches).toHaveCount(0);

    // Main chat, once both are done: one launch row per subagent and the main answer, none of
    // their output.
    await panel.getByTestId('subagent-back').click();
    await expect(answers.filter({ hasText: 'FINISHED:' })).toBeVisible();
    await expect(launches.filter({ hasText: 'Count files' })).toHaveCount(1);
    await expect(launches.filter({ hasText: 'Spell word' })).toHaveCount(1);
    await expect(answers.filter({ hasText: /COUNT:|SPELL:/ })).toHaveCount(0);
    await expect(entries.filter({ hasText: 'Count files' }).getByTestId('subagent-dismiss')).toBeVisible();
    await expect(spell.getByTestId('subagent-dismiss')).toBeVisible();

    // A finished subagent still opens on its own stream, with its report and not the main answer.
    await spell.click();
    await expect(answers.filter({ hasText: /SPELL:.*PINEAPPLE/ }).last()).toBeVisible();
    await expect(answers.filter({ hasText: 'FINISHED:' })).toHaveCount(0);
  });
}

/**
 * Codex chat/terminal switch base matrix.
 *
 * A cold headless Codex process is created (through the real compute-node
 * action when Codex is funded, or directly as an AgenticProcess entity when
 * createProcess returns its typed preflight funding refusal on an unfunded
 * host), opened through production navigation, and checked before/after a
 * browser reload. The source contract test pins the shared switch seam used by
 * the live C04-C15 permutations without starting a paid/non-deterministic turn.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from '@playwright/test';
import { apiBase, apiContext } from '../_shared/api';
import { withViewMode } from '../_shared/view-mode';

const FUNDING_PREFLIGHT_CODES = [
  'signed_out',
  'not_authenticated',
  'budget_used',
  'budget_not_ready',
  'key_rejected',
  'pinned_source_unavailable',
  'model_unavailable',
];

test('C01/C03/C09/C10: a new headless Codex opens as chat and reload preserves transport identity', async ({
  page,
}) => {
  const api = await apiContext();
  const create = await api.post(`${apiBase()}/api/v1/graph/compute_node/@local/createProcess`, {
    data: {
      context: {
        workdir: '/tmp',
        worker_type: 'codex',
        permission_mode: 'bypassPermissions',
      },
      visible: false,
      pty_mode: false,
    },
  });
  let processId: string;
  if (create.status() === 200) {
    const payload = await create.json();
    processId = payload?.data?.id as string;
  } else {
    // createProcess enforces LLM funding preflight before persisting a process.
    // On an unfunded host, verify the typed preflight refusal and seed the cold
    // headless Codex entity directly (this test runs no model turn).
    expect(create.status()).toBe(400);
    const refusal = (await create.json()) as {
      data?: { launch_failure?: { code?: string; phase?: string; worker_type?: string } };
    };
    expect(refusal?.data?.launch_failure?.phase).toBe('preflight');
    expect(refusal?.data?.launch_failure?.worker_type).toBe('codex');
    expect(FUNDING_PREFLIGHT_CODES).toContain(refusal?.data?.launch_failure?.code);

    const seed = await api.post(`${apiBase()}/api/v1/graph/agentic_process`, {
      data: {
        worker_type: 'codex',
        visible: false,
        pty_mode: false,
        context_data: {
          workdir: '/tmp',
          worker_type: 'codex',
          permission_mode: 'bypassPermissions',
        },
      },
    });
    expect(seed.status()).toBe(200);
    const seeded = await seed.json();
    processId = seeded?.data?.id as string;
  }
  expect(processId).toMatch(/^[0-9a-f-]{36}$/);

  try {
    await page.addInitScript(() => {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    });
    await page.goto(withViewMode(`/dock/shell/agentic_process-${processId}`, 'standard'));

    await expect(page).toHaveURL(new RegExp(`/dock/shell/agentic_process-${processId}`));
    const active = page.locator('[data-testid="terminal-panel"][data-active="true"]');
    await expect(active).toHaveAttribute('data-pty-mode', 'false');
    await expect(active.getByTestId('simple-chat-pane')).toBeVisible();
    await expect(active.locator('.xterm')).toHaveCount(0);
    // Headless ⇒ the Chat surface, so Chat is the lit segment.
    await expect(active.getByTestId('session-surface-chat')).toHaveAttribute('aria-checked', 'true');

    await page.reload();
    await expect(page).toHaveURL(new RegExp(`/dock/shell/agentic_process-${processId}`));
    await expect(active).toHaveAttribute('data-pty-mode', 'false');
    await expect(active.getByTestId('simple-chat-pane')).toBeVisible();

    const entity = await api.get(`${apiBase()}/api/v1/graph/agentic_process/${processId}`);
    const data = (await entity.json())?.data;
    expect(data.worker_type).toBe('codex');
    expect(data.pty_mode).toBe(false);
    expect(data.id).toBe(processId);
  } finally {
    await api.delete(`${apiBase()}/api/v1/graph/agentic_process/${processId}`);
    await api.dispose();
  }
});

test('C02-C16: transport switching stays one URL-first process with busy and accessibility guards', () => {
  const repo = join(process.cwd(), '..');
  // The chat⇄terminal switch is `SessionRunsAsSwitch` (Vibe open or closed); the
  // always-mounted TerminalPanel owns the transport hook so its startup child
  // cannot swallow a mode change.
  const modeSwitch = readFileSync(
    join(repo, 'ui/src/components/terminal/interactive-terminal/SessionRunsAsSwitch.tsx'),
    'utf8',
  );
  const modeSwitchHook = readFileSync(
    join(repo, 'ui/src/components/terminal/interactive-terminal/use-process-surface.ts'),
    'utf8',
  );
  const terminalPanel = readFileSync(join(repo, 'ui/src/components/terminal/TerminalPanel.tsx'), 'utf8');
  const sdk = readFileSync(join(repo, 'ts_sdk/src/process/agentic-process.ts'), 'utf8');
  const backend = readFileSync(join(repo, 'flow_sdk/builtin/agentic_process/agentic_process.py'), 'utf8');

  expect(terminalPanel).toContain('useProcessSurface');
  expect(modeSwitchHook).toContain('.switchMode(');
  expect(terminalPanel).toContain('data-worker-session-id');
  expect(terminalPanel).toContain('data-pty-mode');
  expect(modeSwitch).toContain('data-testid="session-runs-as-switch"');
  expect(modeSwitch).toContain('aria-checked={active}');
  expect(modeSwitch).toContain('aria-disabled={gated || undefined}');
  expect(sdk).toContain('_pendingTransport');
  expect(sdk).toMatch(/switchMode\(\s*mode: WorkerMode\b/);
  expect(backend).toContain('@action.post(action_name="switch-mode")');
  expect(backend).toContain('message="a turn is in flight"');
});

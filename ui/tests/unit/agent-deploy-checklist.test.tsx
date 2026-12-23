/**
 * `AgentDeployChecklist` — the pre-deploy setup list above the Deploy button.
 *
 * Only a missing cloud sign-in holds a deploy back: the deploy links the project to the cloud and commits and pushes
 * a git checkout itself. Under it, what the deploy commits and pushes.
 *
 * Every probe is mocked at its hook boundary.
 */
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  hubOnly: false,
  cloudAuthed: true,
  requireCloudLogin: vi.fn(() => Promise.resolve({ ok: true } as { ok: boolean; error?: string })),
  versionState: vi.fn(() =>
    Promise.resolve({ published: true, published_commit: 'abc1234', has_repo: true, pending_changes: 0 }),
  ),
  notifyError: vi.fn(),
  notifySuccess: vi.fn(),
}));

vi.mock('@src/hooks/use-cloud-authed', () => ({ useCloudAuthed: () => mocks.cloudAuthed }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => mocks.requireCloudLogin }));
vi.mock('@src/navigation/hub-runtime', () => ({ isHubOnly: () => mocks.hubOnly }));
vi.mock('@src/notifications', () => ({
  notify: { error: mocks.notifyError, success: mocks.notifySuccess, info: vi.fn(), warning: vi.fn() },
}));

import { AgentDeployChecklist } from '@src/components/assets/editor/agent-profile/AgentDeployChecklist';

const agent = {
  typeId: { type: 'agent', id: 'a1', toString: () => 'agent-a1' },
  project_id: '11111111-1111-4111-8111-111111111111',
  updated_date: undefined,
  versionState: mocks.versionState,
} as never;

/** The row's rendered status, as StepList stamps it. */
const status = (id: string) => screen.getByTestId(`agent-deploy-step-${id}`).getAttribute('data-status');
const row = (id: string) => screen.queryByTestId(`agent-deploy-step-${id}`);
/** Every action button currently on screen, by test id. */
const actionIds = () => screen.queryAllByTestId(/^agent-deploy-action-/).map((el) => el.getAttribute('data-testid'));

async function renderChecklist(onReadiness = vi.fn(), subject: never = agent) {
  const result = render(<AgentDeployChecklist agent={subject} onReadinessChange={onReadiness} />);
  // The version read is async; its upload note says it has landed.
  await screen.findByTestId('agent-deploy-uploads');
  return { ...result, onReadiness };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.hubOnly = false;
  mocks.cloudAuthed = true;
  mocks.requireCloudLogin.mockResolvedValue({ ok: true });
  mocks.versionState.mockResolvedValue({
    published: true,
    published_commit: 'abc1234',
    has_repo: true,
    pending_changes: 0,
  });
});

afterEach(cleanup);

describe('AgentDeployChecklist', () => {
  it('lists nothing when the agent can deploy', async () => {
    const { onReadiness } = await renderChecklist();

    expect(screen.queryByTestId('agent-deploy-checklist')).not.toBeInTheDocument();
    expect(actionIds()).toEqual([]);
    await vi.waitFor(() => expect(onReadiness).toHaveBeenLastCalledWith(true));
  });

  it('asks for a missing cloud sign-in, and signs in through the cloud-login gate', async () => {
    mocks.cloudAuthed = false;
    const { onReadiness } = await renderChecklist();

    expect(actionIds()).toEqual(['agent-deploy-action-cloud-login']);
    expect(status('cloud-login')).toBe('idle');
    expect(screen.getByTestId('agent-deploy-step-cloud-login')).toContainElement(
      screen.getByTestId('agent-deploy-action-cloud-login'),
    );
    await vi.waitFor(() => expect(onReadiness).toHaveBeenLastCalledWith(false));

    await userEvent.click(screen.getByTestId('agent-deploy-action-cloud-login'));

    expect(mocks.requireCloudLogin).toHaveBeenCalledTimes(1);
  });

  it('reports a cancelled sign-in instead of failing silently', async () => {
    mocks.cloudAuthed = false;
    mocks.requireCloudLogin.mockResolvedValue({ ok: false, error: 'Login was canceled.' });
    await renderChecklist();

    await userEvent.click(screen.getByTestId('agent-deploy-action-cloud-login'));

    await vi.waitFor(() => expect(mocks.notifyError).toHaveBeenCalled());
    expect(mocks.notifyError.mock.calls[0][0]).toMatchObject({ forceToast: true });
  });

  it('never asks to publish: the deploy uploads local edits itself', async () => {
    mocks.versionState.mockResolvedValue({
      published: true,
      published_commit: 'abc1234',
      has_repo: true,
      pending_changes: 2,
    });
    const { onReadiness } = await renderChecklist();

    expect(row('version')).not.toBeInTheDocument();
    expect(actionIds()).toEqual([]);
    await vi.waitFor(() => expect(onReadiness).toHaveBeenLastCalledWith(true));
  });

  it('a deployment with no main agent has no version to read: it never blocks the host', async () => {
    const onReadiness = vi.fn();
    render(<AgentDeployChecklist agent={null} onReadinessChange={onReadiness} />);
    await vi.waitFor(() => expect(onReadiness).toHaveBeenCalled());
    expect(onReadiness.mock.calls.every(([ready]) => ready !== false)).toBe(true);
    expect(mocks.versionState).not.toHaveBeenCalled();
  });

  it('renders nothing on the hub, which has no local project to check', () => {
    mocks.hubOnly = true;
    render(<AgentDeployChecklist agent={agent} />);

    expect(screen.queryByTestId('agent-deploy-checklist')).not.toBeInTheDocument();
  });

  it('a git checkout with uncommitted work lists what publishing commits, holds nothing back and has no button', async () => {
    mocks.versionState.mockResolvedValue({
      published: true,
      published_commit: 'abc1234',
      has_repo: true,
      pending_changes: 2,
      git_native: true,
      has_remote: true,
      uncommitted: 2,
      uncommitted_paths: ['agents/a.json', 'notes.md'],
      unpushed: 0,
    } as never);
    const onPending = vi.fn();
    const onReadiness = vi.fn();
    render(<AgentDeployChecklist agent={agent} onReadinessChange={onReadiness} onPendingChange={onPending} />);
    expect(await screen.findByTestId('agent-deploy-commit-review')).toHaveTextContent('notes.md');
    expect(screen.getByTestId('agent-deploy-commits')).toHaveTextContent(
      'Publishing commits and pushes these 2 changes',
    );
    expect(within(screen.getByTestId('agent-deploy-commits')).queryByRole('button')).toBeNull();
    expect(onReadiness).toHaveBeenLastCalledWith(true);
    expect(onPending).toHaveBeenLastCalledWith({ uncommitted: 2, unpushed: 0, hasRemote: true });
  });
});

/**
 * `AgentDeployChecklist` — the pre-deploy setup list above the Deploy button.
 *
 * Covers what the component itself owns: that only unmet rows are rendered,
 * that exactly ONE row (the first unmet gate) carries a button, that each
 * button reaches the right seam, and the tri-state readiness handed to the host.
 *
 * A deploy publishes the agent into its project's hub-hosted repository, so the
 * list is: signed in to Flowpad cloud → project linked to cloud, plus
 * committed-and-pushed for a git checkout.
 *
 * The state MAPPING is pinned separately in `agent-deploy-readiness.test.ts`.
 * Every probe is mocked at its hook boundary.
 */
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  hubOnly: false,
  cloudAuthed: true,
  project: {
    id: 'p1',
    name: 'Acme',
    remote: true,
    fs_storage_mount_path: '/w/acme',
    typeId: { toString: () => 'project-p1' },
  } as Record<string, unknown> | null,
  requireCloudLogin: vi.fn(() => Promise.resolve({ ok: true } as { ok: boolean; error?: string })),
  versionState: vi.fn(() =>
    Promise.resolve({ published: true, published_commit: 'abc1234', has_repo: true, pending_changes: 0 }),
  ),
  notifyError: vi.fn(),
  notifySuccess: vi.fn(),
  publishButton: vi.fn(),
}));

vi.mock('@src/hooks/use-cloud-authed', () => ({ useCloudAuthed: () => mocks.cloudAuthed }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => mocks.requireCloudLogin }));
vi.mock('@src/navigation/hub-runtime', () => ({ isHubOnly: () => mocks.hubOnly }));
vi.mock('@src/notifications', () => ({
  notify: { error: mocks.notifyError, success: mocks.notifySuccess, info: vi.fn(), warning: vi.fn() },
}));
vi.mock('@src/components/project-home/ProjectCloudLinkButton', () => ({
  ProjectCloudLinkButton: (props: { project: unknown }) => {
    mocks.publishButton(props);
    return <button data-testid="project-publish">Link to cloud</button>;
  },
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
  const result = render(
    <AgentDeployChecklist project={mocks.project as never} agent={subject} onReadinessChange={onReadiness} />,
  );
  // The version read is async; its upload note says it has landed.
  await screen.findByTestId('agent-deploy-uploads');
  return { ...result, onReadiness };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.hubOnly = false;
  mocks.cloudAuthed = true;
  mocks.project = {
    id: 'p1',
    name: 'Acme',
    remote: true,
    fs_storage_mount_path: '/w/acme',
    typeId: { toString: () => 'project-p1' },
  };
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

  it('offers only the first unmet gate, and signs in through the cloud-login gate', async () => {
    mocks.cloudAuthed = false;
    mocks.project = { ...(mocks.project as Record<string, unknown>), remote: false };
    const { onReadiness } = await renderChecklist();

    expect(actionIds()).toEqual(['agent-deploy-action-cloud-login']);
    expect(screen.queryByTestId('project-publish')).not.toBeInTheDocument();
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

  it('hands the project row to the existing ProjectCloudLinkButton', async () => {
    mocks.project = { ...(mocks.project as Record<string, unknown>), remote: false };
    const { onReadiness } = await renderChecklist();

    expect(status('project')).toBe('idle');
    expect(screen.getByTestId('project-publish')).toBeInTheDocument();
    expect(mocks.publishButton).toHaveBeenCalledWith({ project: mocks.project });
    await vi.waitFor(() => expect(onReadiness).toHaveBeenLastCalledWith(false));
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
    render(<AgentDeployChecklist project={mocks.project as never} agent={null} onReadinessChange={onReadiness} />);
    await vi.waitFor(() => expect(onReadiness).toHaveBeenCalled());
    expect(onReadiness.mock.calls.every(([ready]) => ready !== false)).toBe(true);
    expect(mocks.versionState).not.toHaveBeenCalled();
  });

  it('renders nothing on the hub, which has no local project to check', () => {
    mocks.hubOnly = true;
    render(<AgentDeployChecklist project={mocks.project as never} agent={agent} />);

    expect(screen.queryByTestId('agent-deploy-checklist')).not.toBeInTheDocument();
  });

  it('a git checkout with uncommitted work commits and pushes from the row, and blocks Launch until then', async () => {
    const push = vi.fn(() => Promise.resolve({ ok: true }));
    const getStatus = () => Promise.resolve({ files: [{ path: 'agents/a.json' }, { path: 'notes.md' }] });
    mocks.project = { ...mocks.project, getGitWorkdir: () => Promise.resolve({ push, getStatus }) };
    mocks.versionState.mockResolvedValue({
      published: true,
      published_commit: 'abc1234',
      has_repo: true,
      pending_changes: 2,
      git_native: true,
      has_remote: true,
      uncommitted: 2,
      unpushed: 0,
    } as never);
    const { onReadiness } = await renderChecklist();
    await vi.waitFor(() => expect(onReadiness).toHaveBeenLastCalledWith(false));
    await userEvent.click(screen.getByTestId('agent-deploy-action-commit'));
    expect(await screen.findByTestId('agent-deploy-commit-review')).toHaveTextContent('notes.md');
    expect(push).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId('agent-deploy-commit-confirm'));
    await vi.waitFor(() => expect(push).toHaveBeenCalledOnce());
    expect(mocks.versionState.mock.calls.length).toBeGreaterThan(1);
  });
});

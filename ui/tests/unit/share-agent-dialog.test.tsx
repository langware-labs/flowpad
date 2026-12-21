/** The share-an-agent dialog: adds the picked addresses, and the two things anyone with the link may do. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Agent, cloudManager, dataManager, type AgentVersionState, type PublicDeploymentsState } from '@sdk';
import { ShareAgentDialog } from '@src/components/assets/editor/agent-profile/ShareAgentDialog';
import { endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';

const shareAgentByEmail = vi.fn();

vi.mock('@src/components/assets/editor/agent-profile/share-agent', () => ({
  shareAgentByEmail: (...args: unknown[]) => shareAgentByEmail(...args),
}));
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useAuth: () => ({ currentUser: { id: 'u1', email: 'me@example.com' } }),
}));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({
  ContactPicker: ({ onChange, testId }: { onChange: (v: unknown[]) => void; testId?: string }) => (
    <button data-testid={testId} onClick={() => onChange([{ email: 'bob@example.com' }])}>
      pick
    </button>
  ),
}));
vi.mock('@src/components/contact-picker/AddressBookButton', () => ({ AddressBookButton: () => null }));
const removeMember = vi.fn();
let roster: { user_id: string; email: string; name?: string; roles: string[] }[] = [];
vi.mock('@src/hooks/use-members', () => ({
  useMembers: () => ({ members: roster, ready: true, removeMember, refresh: vi.fn() }),
}));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } }));

const SOURCE_ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoints: () => ({
    endpoints: [{ id: SOURCE_ID, name: 'My key', enabled: true, isAllowedAction: () => true }],
  }),
}));

const AGENT_ID = '6db21f3e-7425-44e7-bafc-8c81b58d6464';
const HUB = 'https://staging.flowpad.ai';
const agent = new Agent({ id: AGENT_ID, name: 'crm', title: 'CRM manager' });
const version = (published: boolean): AgentVersionState => ({
  published,
  published_commit: published ? 'deadbeef' : '',
  has_repo: true,
  pending_changes: 0,
});

function renderDialog(state: AgentVersionState | null = version(true)) {
  const onOpenChange = vi.fn();
  render(<ShareAgentDialog open onOpenChange={onOpenChange} agent={agent} version={state} onPublished={vi.fn()} />);
  return { onOpenChange };
}

/** The hub's visitor grant (GET reads, PUT sets, DELETE clears) and the agent's invite state, in memory. */
let visitorRoles: string[];
let writes: { method: string; roles?: string[] }[];
let refuseWrites: boolean;
function inviteState(state: PublicDeploymentsState) {
  vi.spyOn(agent, 'publicDeployments').mockResolvedValue(state);
}

beforeEach(() => {
  shareAgentByEmail.mockReset();
  visitorRoles = [];
  writes = [];
  refuseWrites = false;
  vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue(HUB);
  inviteState({ settings: null, codes: [], deployments: [] });
  vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
    if (info.method !== 'GET') {
      const roles = (info.bodyParameters as { roles?: string[] } | undefined)?.roles;
      writes.push(info.method === 'PUT' ? { method: 'PUT', roles } : { method: info.method });
      if (refuseWrites) return Promise.reject(new Error('refused'));
      visitorRoles = info.method === 'PUT' ? (roles ?? []) : [];
    }
    return Promise.resolve({ audience: 'visitor', roles: visitorRoles });
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ShareAgentDialog', () => {
  it('adds the picked address and stays open for more', async () => {
    shareAgentByEmail.mockResolvedValue({ granted: ['bob@example.com'], failed: [] });
    const { onOpenChange } = renderDialog();

    expect(screen.getByTestId('share-agent-dialog')).toHaveTextContent('Share CRM manager');
    fireEvent.click(screen.getByTestId('share-agent-input'));
    fireEvent.click(screen.getByTestId('share-agent-submit'));

    await waitFor(() => expect(shareAgentByEmail).toHaveBeenCalledWith(agent, ['bob@example.com']));
    await waitFor(() => expect(screen.getByTestId('share-agent-submit')).toBeEnabled());
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it('Done waits while someone is picked and not added', async () => {
    shareAgentByEmail.mockResolvedValue({ granted: ['bob@example.com'], failed: [] });
    renderDialog();
    fireEvent.click(screen.getByTestId('share-agent-input'));
    expect(screen.getByTestId('share-agent-done')).toBeDisabled();
    fireEvent.click(screen.getByTestId('share-agent-submit'));
    await waitFor(() => expect(screen.getByTestId('share-agent-done')).toBeEnabled());
  });

  it('offers no link to copy while the hub address is unknown', () => {
    vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue('');
    renderDialog();
    expect(screen.queryByTestId('agent-launch-link-copy')).toBeNull();
  });

  it('names the address when one fails', async () => {
    shareAgentByEmail.mockResolvedValue({
      granted: [],
      failed: [{ email: 'bob@example.com', reason: 'Only the agent’s owner can share it' }],
    });
    renderDialog();

    fireEvent.click(screen.getByTestId('share-agent-input'));
    fireEvent.click(screen.getByTestId('share-agent-submit'));

    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('bob@example.com'));
    expect(screen.getByRole('alert').textContent).toContain('Only the agent’s owner can share it');
  });

  it('lists who the agent is shared with, not the owner, and removes one', async () => {
    roster = [
      { user_id: 'u1', email: 'me@example.com', roles: ['owner'] },
      { user_id: 'u2', email: 'ozzie@example.com', roles: ['reader'] },
    ];
    renderDialog();

    const list = screen.getByTestId('share-agent-members');
    expect(list.textContent).toContain('ozzie@example.com');
    expect(list.textContent).not.toContain('me@example.com');
    fireEvent.click(screen.getByTestId('share-agent-remove-u2'));
    await waitFor(() => expect(removeMember).toHaveBeenCalledWith('u2'));
    roster = [];
  });

  it('refuses to send with nobody picked', async () => {
    renderDialog();

    fireEvent.click(screen.getByTestId('share-agent-submit'));

    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    expect(shareAgentByEmail).not.toHaveBeenCalled();
  });

  it('offers an unpublished agent Publish only, and nothing while its version is unknown', () => {
    renderDialog(version(false));
    expect(screen.getByTestId('share-agent-publish')).toBeInTheDocument();
    expect(screen.queryByTestId('agent-public-access')).toBeNull();
    expect(screen.queryByTestId('agent-launch-link-copy')).toBeNull();
    cleanup();

    renderDialog(null);
    expect(screen.queryByTestId('share-agent-publish')).toBeNull();
    expect(screen.queryByTestId('agent-public-access')).toBeNull();
  });

  it('copies the hub launch link once published', () => {
    renderDialog();
    expect(screen.getByTestId('agent-launch-link-copy')).toHaveAttribute('title', `${HUB}/launch?agent=${AGENT_ID}`);
  });
});

describe('Anyone with the link', () => {
  const view = () => screen.getByTestId('agent-public-access');
  const run = () => screen.getByTestId('agent-public-run');
  const isOn = (el: HTMLElement) => waitFor(() => expect(el).toHaveAttribute('data-state', 'checked'));
  const isOff = (el: HTMLElement) => waitFor(() => expect(el).toHaveAttribute('data-state', 'unchecked'));
  const ready = () => waitFor(() => expect(run()).toBeEnabled());

  it('can view: on grants the reader role, off clears the stamp', async () => {
    renderDialog();
    await ready();
    fireEvent.click(view());
    await isOn(view());
    fireEvent.click(view());
    await isOff(view());
    expect(writes).toEqual([{ method: 'PUT', roles: ['reader'] }, { method: 'DELETE' }]);
  });

  it('each switch keeps the role the other one needs', async () => {
    visitorRoles = ['reader'];
    vi.spyOn(agent, 'enablePublicDeployments').mockResolvedValue({} as never);
    renderDialog();
    await ready();
    inviteState({ settings: { allow_visitor_deployment: true, mode: 'link' } as never, codes: [], deployments: [] });
    fireEvent.click(run());
    await isOn(run());
    fireEvent.click(view());
    await isOff(view());
    expect(writes).toEqual([
      { method: 'PUT', roles: ['reader', 'runner'] },
      { method: 'PUT', roles: ['runner'] },
    ]);
  });

  it('neither switch moves until what the link allows now is read', async () => {
    visitorRoles = ['reader', 'runner'];
    vi.spyOn(agent, 'publicDeployments').mockRejectedValue(new Error('offline'));
    renderDialog();
    expect(await screen.findByTestId('agent-public-unread')).toBeInTheDocument();
    await isOn(view());
    expect(view()).toBeDisabled();
    expect(run()).toBeDisabled();
  });

  it('can view stays as it was when the hub refuses, and says so', async () => {
    refuseWrites = true;
    renderDialog();
    await ready();
    fireEvent.click(view());
    await screen.findByRole('alert');
    expect(view()).toHaveAttribute('data-state', 'unchecked');
    expect(view()).toBeEnabled();
  });

  it('can run: turns link machines on, paid from the first endpoint the owner may allocate from', async () => {
    const enable = vi.spyOn(agent, 'enablePublicDeployments').mockResolvedValue({} as never);
    renderDialog();
    await ready();
    fireEvent.click(run());
    await waitFor(() =>
      expect(enable).toHaveBeenCalledWith(
        expect.objectContaining({ mode: 'link', llm_source: endpointTypeId(SOURCE_ID) }),
      ),
    );
    await waitFor(() => expect(writes).toEqual([{ method: 'PUT', roles: ['runner'] }]));
  });

  it('invite codes alone read as neither "can view" nor "can run"; off keeps the codes working', async () => {
    visitorRoles = ['runner'];
    const settings = { allow_visitor_deployment: true, mode: 'code', max_deployments: 5, cap_usd: 2 } as never;
    inviteState({ settings, codes: [], deployments: [] });
    renderDialog();
    await ready();
    await isOff(view());
    await isOff(run());
    cleanup();

    const enable = vi.spyOn(agent, 'enablePublicDeployments').mockResolvedValue({} as never);
    const disable = vi.spyOn(agent, 'disablePublicDeployments').mockResolvedValue({} as never);
    inviteState({
      settings: { ...(settings as object), mode: 'link' } as never,
      codes: [{ id: 'c1', state: 'unused' } as never],
      deployments: [],
    });
    renderDialog();
    await ready();
    await isOn(run());
    fireEvent.click(run());
    await waitFor(() => expect(enable).toHaveBeenCalledWith(expect.objectContaining({ mode: 'code' })));
    expect(disable).not.toHaveBeenCalled();
  });
});

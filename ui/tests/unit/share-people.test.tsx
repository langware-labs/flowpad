/** Sharing a deployment by name: what is sent to the hub, and what the dialog says about each address. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Agent, AgentMode, dataManager, Deployment } from '@sdk';
import { ShareDeploymentDialog } from '@src/components/assets/editor/agent-profile/ShareDeploymentDialog';

vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useAuth: () => ({ currentUser: { id: 'u1', email: 'me@example.com' } }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: {} }) }));
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoints: () => ({ endpoints: [], isLoading: false }),
}));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({
  ContactPicker: (p: { onChange: (v: unknown[]) => void; testId?: string; trailing?: React.ReactNode }) => (
    <>
      <button data-testid={p.testId} onClick={() => p.onChange([{ email: 'Bob@x.com' }, { email: 'carol@x.com' }])} />
      {p.trailing}
    </>
  ),
}));
vi.mock('@src/components/contact-picker/AddressBookButton', () => ({ AddressBookButton: () => null }));
const members = vi.hoisted(() => ({ roster: [] as object[], removeMember: vi.fn(), refresh: vi.fn() }));
vi.mock('@src/hooks/use-members', () => ({
  useMembers: () => ({ members: members.roster, removeMember: members.removeMember, refresh: members.refresh }),
}));

const ID = '22222222-2222-4222-8222-222222222222';
const hubError = (status: number, detail?: string) =>
  Object.assign(new Error(`status ${status}`), { response: { status, data: detail ? { detail } : {} } });
const deployment = (provider = 'e2b') =>
  new Deployment({
    id: ID,
    name: 'brief-1',
    target: { provider, scope: 'machine' },
    status: { sync_state: 'current', provider_state: 'running' },
  } as never);

const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'brief' } as never);
const onClose = vi.fn();
let refuse: Record<string, Error>;
/** What the hub answers when the roster is read again. */
let roster: object[];
let roleChanges: unknown[];
let sent: { url: string; reflected: boolean; body: Record<string, unknown> }[];
beforeEach(() => {
  members.roster = [];
  refuse = {};
  roster = [];
  roleChanges = [];
  sent = [];
  vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
    if (info.method === 'GET') return Promise.resolve(roster);
    if (info.method === 'PUT') return Promise.resolve(roleChanges.push(info.bodyParameters));
    const body = info.bodyParameters as { recipient_email: string };
    sent.push({ url: info.fullActionUrl, reflected: info.hubReflect, body });
    const refusal = refuse[body.recipient_email];
    return refusal ? Promise.reject(refusal) : Promise.resolve([]);
  });
  render(<ShareDeploymentDialog agent={agent} deployment={deployment()} onClose={onClose} />);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});
const add = () => {
  fireEvent.click(screen.getByTestId('share-people-input'));
  fireEvent.click(screen.getByTestId('share-people-submit'));
};

describe('Sharing by name', () => {
  it('lets each person use this deployment, and nothing on the agent', async () => {
    add();
    await waitFor(() => expect(members.refresh).toHaveBeenCalled());
    expect(sent.map((s) => s.body)).toEqual(
      ['bob@x.com', 'carol@x.com'].map((recipient_email) => ({
        recipient_email,
        invitation_targets: [{ typeid: `deployment-${ID}`, roles: ['runner'] }],
      })),
    );
    expect(sent[0]).toMatchObject({ url: expect.stringContaining(`deployment/${ID}/members`), reflected: true });
    expect(onClose).not.toHaveBeenCalled();
  });

  it('one refused address is named and the other is added; a person who is in already is not a failure', async () => {
    refuse = { 'bob@x.com': hubError(400, 'use change_role'), 'carol@x.com': hubError(403, 'Not allowed') };
    roster = [{ user_id: 'u2', email: 'Bob@x.com', roles: ['editor'] }];
    add();
    expect(await screen.findByRole('alert')).toHaveTextContent(/^carol@x\.com — Not allowed$/);
    expect(roleChanges).toEqual([]);
  });

  it('a member whose role cannot use it is given one that can; one the hub does not list is not called added', async () => {
    refuse = { 'bob@x.com': hubError(400, 'use change_role'), 'carol@x.com': hubError(400, 'use change_role') };
    roster = [{ user_id: 'u2', email: 'bob@x.com', roles: ['reader'] }];
    add();
    expect(await screen.findByRole('alert')).toHaveTextContent(/^carol@x\.com — They were added before/);
    expect(roleChanges).toEqual([{ user_id: 'u2', roles: ['reader', 'runner'] }]);
  });

  it('a hub that failed added nobody: the address stays, to be tried again', async () => {
    refuse = { 'bob@x.com': hubError(500), 'carol@x.com': hubError(502) };
    add();
    expect(await screen.findByRole('alert')).toHaveTextContent('bob@x.com — The invitation was not sent. Try again.');
    expect(members.refresh).not.toHaveBeenCalled();
  });

  it('Done invites whoever is still picked, and closes only when everyone is in', async () => {
    refuse = { 'carol@x.com': hubError(403, 'Not allowed') };
    fireEvent.click(screen.getByTestId('share-people-input'));
    fireEvent.click(screen.getByTestId('share-people-done'));
    expect(await screen.findByRole('alert')).toHaveTextContent('carol@x.com');
    expect(onClose).not.toHaveBeenCalled();
    refuse = {};
    fireEvent.click(screen.getByTestId('share-people-done'));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(sent.map((s) => s.body.recipient_email)).toEqual(['bob@x.com', 'carol@x.com', 'carol@x.com']);
  });

  it('says it when nobody is picked', () => {
    fireEvent.click(screen.getByTestId('share-people-submit'));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('lists who can talk to it, not the owner, the machine or a reader of the project, and removes one', async () => {
    cleanup();
    members.roster = [
      { user_id: 'u1', email: 'me@example.com', roles: ['owner'] },
      { type: 'identity', id: 'i1', name: 'brief', roles: ['runner'] },
      { user_id: 'u3', email: 'reader@example.com', roles: ['reader'] },
      { user_id: 'u2', email: 'ozzie@example.com', roles: ['reader', 'runner'] },
    ];
    render(<ShareDeploymentDialog agent={agent} deployment={deployment()} onClose={onClose} />);
    expect(screen.getByTestId('share-people-members').querySelectorAll('li')).toHaveLength(1);
    fireEvent.click(screen.getByTestId('share-people-remove-u2'));
    await waitFor(() => expect(members.removeMember).toHaveBeenCalledWith('u2'));
  });

  it('says so when the agent runs on your own machine, which no link or code opens', () => {
    expect(screen.queryByText(/your own machine/)).toBeNull();
    expect(screen.getByTestId('share-choose-link')).toBeTruthy();
    cleanup();
    render(<ShareDeploymentDialog agent={agent} deployment={deployment('user_machine')} onClose={onClose} />);
    expect(screen.getByText(/your own machine/)).toBeTruthy();
    expect(screen.queryByTestId('share-choose-link')).toBeNull();
    expect(screen.queryByTestId('share-choose-codes')).toBeNull();
  });

  it('of a private deployment: removing a person deletes their machine, so it is asked first', async () => {
    cleanup();
    members.roster = [{ user_id: 'u2', email: 'ozzie@example.com', roles: ['runner'] }];
    const own = Object.assign(deployment(), { agent_mode: AgentMode.Private });
    render(<ShareDeploymentDialog agent={agent} deployment={own} onClose={onClose} />);
    fireEvent.click(screen.getByTestId('share-people-remove-u2'));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Their machine is deleted');
    expect(members.removeMember).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(members.removeMember).toHaveBeenCalledWith('u2'));
  });
});

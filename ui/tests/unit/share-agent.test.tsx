/** Sharing an agent shares its project: published first, then the people join it with the role that was picked. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk/react/hooks', () => ({ useAuth: () => ({ currentUser: { id: 'me' } }) }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => () => Promise.resolve({ ok: true }) }));
vi.mock('@src/components/contact-picker/AddressBookButton', () => ({ AddressBookButton: () => null }));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({
  ContactPicker: ({ onChange }: { onChange: (people: object[]) => void }) => (
    <button onClick={() => onChange([{ type: 'user', email: 'Dana@x.test', name: 'Dana' }])}>pick</button>
  ),
}));

import { Agent, Project, TypeId } from '@sdk';
import { AgentAccess, shareAgent } from '@src/components/assets/editor/agent-profile/share-agent';
import { ShareAgentDialog } from '@src/components/assets/editor/agent-profile/ShareAgentDialog';

const PROJECT = '5c0f3b7e-8a52-4c55-9f0e-2f1a6d1c7b11';
const AGENT = new TypeId('agent', 'cad37737-7000-4e9b-bc1e-03ee827ff13c');
const opts = { opens: AGENT, callbackOverride: `/project/${PROJECT}?opens=${AGENT.toString()}` };
const refusal = (status: number, message: string, data = {}) =>
  Object.assign(new Error(message), { response: { status, data: { message, data } } });

const project = {
  id: PROJECT,
  name: 'ops',
  inviteMember: vi.fn(),
  addGroupMember: vi.fn(),
  setMemberRole: vi.fn(),
  fetchMembers: vi.fn(),
};
const agent = { typeId: AGENT, name: 'Monitoring', publishForSharing: vi.fn() };

beforeEach(() => {
  vi.resetAllMocks();
  project.fetchMembers.mockResolvedValue([]);
});
afterEach(() => cleanup());

describe('shareAgent', () => {
  it('raises someone who is in the project already, then tells them about the agent', async () => {
    project.inviteMember.mockRejectedValueOnce(refusal(400, 'Already a member: use change_role'));
    project.fetchMembers.mockResolvedValue([{ type: 'user', user_id: 'u1', email: 'dana@x.test', roles: ['reader'] }]);

    const outcome = await shareAgent(project, AGENT, { people: ['dana@x.test'], teams: [], access: AgentAccess.Edit });

    expect(outcome).toEqual({ shared: ['dana@x.test'], failed: [] });
    expect(project.setMemberRole).toHaveBeenCalledWith('u1', 'editor');
    expect(project.inviteMember).toHaveBeenLastCalledWith('dana@x.test', 'editor', opts);
  });

  it('never takes a role from a team that can do more', async () => {
    const team = new TypeId('team', PROJECT);
    project.fetchMembers.mockResolvedValue([{ type: 'team', id: team.id, roles: ['admin'] }]);

    await shareAgent(project, AGENT, { people: [], teams: [team], access: AgentAccess.View });

    expect(project.addGroupMember).toHaveBeenCalledWith(team, ['admin'], opts);
  });
});

describe('ShareAgentDialog', () => {
  const show = () =>
    render(
      <ShareAgentDialog agent={agent as unknown as Agent} project={project as unknown as Project} onClose={vi.fn()} />,
    );

  it('says the whole project is shared, and shares it for viewing unless editing is picked', async () => {
    show();
    expect(screen.getByTestId('share-agent-dialog').textContent).toContain('the whole project is shared');
    fireEvent.click(screen.getByText('pick'));
    fireEvent.click(screen.getByTestId('share-agent-submit'));

    await waitFor(() => expect(screen.getByTestId('share-agent-done').textContent).toContain('Dana'));
    expect(agent.publishForSharing).toHaveBeenCalledWith({ commitChanges: false });
    expect(project.inviteMember).toHaveBeenCalledWith('dana@x.test', 'reader', opts);
  });

  it('asks before committing changes that are not in git yet, and shares nothing until then', async () => {
    agent.publishForSharing.mockRejectedValueOnce(refusal(409, 'commit first', { code: 'not_committed' }));
    show();
    fireEvent.click(screen.getByText('pick'));
    fireEvent.click(screen.getByTestId('share-agent-submit'));

    await waitFor(() => expect(screen.getByTestId('share-agent-unsaved')).toBeTruthy());
    expect(project.inviteMember).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('share-agent-submit'));
    await waitFor(() => expect(project.inviteMember).toHaveBeenCalled());
    expect(agent.publishForSharing).toHaveBeenLastCalledWith({ commitChanges: true });
  });
});

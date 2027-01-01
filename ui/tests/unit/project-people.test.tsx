/**
 * Project Home's People tab: the project's stakeholders (rooms and trusted people) beside its members;
 * a stakeholder is detached in place, and Undo attaches it again — both through the SDK.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { Project } from '@sdk';

vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: [{ user_id: 'u1', name: 'Noa Levi', roles: ['owner'] }] }) }));
vi.mock('@src/components/contact-picker/ContactsDialog', () => ({
  ContactsDialog: ({ open, attachTo }: { open: boolean; attachTo: Project | null }) =>
    open ? <div data-testid="book">{attachTo ? `attach:${attachTo.name}` : 'browse'}</div> : null,
}));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  useChannelAttribution: () => ({ attributionForChannel: () => ({ label: 'Slack' }) }),
  SourceChip: () => null,
}));

import { PeoplePanel } from '@src/components/stakeholders/PeoplePanel';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('lists members and stakeholders; detach and Undo go through the project', async () => {
  const room = { channel: 'slack', address: 'C1', name: '#acme-dev' };
  const project = new Project({
    id: '55555555-5555-4555-8555-555555555555',
    name: 'acme',
    stakeholders: { rooms: [room], profiles: [{ channel: 'slack', address: 'U1', name: 'Yossi Katz' }] },
  });
  const set = vi.spyOn(project, 'setStakeholder').mockResolvedValue();
  render(<PeoplePanel project={project} />);

  expect(screen.getByTestId('people-members').textContent).toContain('Noa Levi');
  const [first, second] = screen.getAllByTestId('people-stakeholder');
  expect(first.textContent).toContain('#acme-dev');
  expect(first.textContent).toContain('Slack room');
  expect(second.textContent).toContain('Yossi Katz');

  fireEvent.click(within(first).getByTestId('people-detach'));
  await waitFor(() => expect(screen.getByTestId('people-detached').textContent).toContain('#acme-dev detached'));
  expect(set).toHaveBeenLastCalledWith('room', expect.objectContaining(room), false);
  fireEvent.click(screen.getByTestId('people-undo'));
  await waitFor(() => expect(screen.queryByTestId('people-detached')).toBeNull());
  expect(set).toHaveBeenLastCalledWith('room', expect.objectContaining(room), true);

  fireEvent.click(screen.getByTestId('people-attach'));
  expect(screen.getByTestId('book').textContent).toBe('attach:acme');
});

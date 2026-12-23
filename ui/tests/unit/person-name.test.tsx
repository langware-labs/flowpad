/**
 * A person's name opens their contact card wherever it is drawn. Somebody who is not a contact yet is an
 * untrusted person: the card offers Trust, which adds them, and then it is the full card.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { Conversation, dataContext, User } from '@sdk';

const state = vi.hoisted(() => ({ contacts: [] as unknown[], members: [] as unknown[] }));
vi.mock('@src/components/contact-picker/use-contacts', () => ({ useContacts: () => ({ contacts: state.contacts }) }));
vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: state.members }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: null }) }));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  useChannelAttribution: () => ({ attributionFor: () => null }),
  SourceChip: () => null,
  channelLabel: (c: string) => c,
}));
vi.mock('@src/components/stakeholders/StakeholderProjects', () => ({ StakeholderProjects: () => null }));
vi.mock('@src/hooks/use-action', () => ({ useAction: () => ({ data: [], loading: false }) }));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => ({ cloudUser: { id: 'me', email: 'me@local.test' } }),
}));

import { PeopleMenu } from '@src/components/contacts/PeopleMenu';
import { ContactName } from '@src/components/contacts/ContactName';

const noa = () =>
  new User({ id: '22222222-2222-4222-8222-222222222222', user_id: 'hub-noa', name: 'Noa Levi', trusted: true });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.assign(state, { contacts: [], members: [] });
});

it("a contact's name opens their card, and the click does not reach the row it sits in", () => {
  state.contacts = [noa()];
  const rowOpened = vi.fn();
  render(
    <div onClick={rowOpened}>
      <ContactName contact={{ name: 'Noa Levi', user_id: 'hub-noa' }} />
    </div>,
  );
  fireEvent.click(screen.getByTestId('person-name'));
  expect(screen.getByTestId('contact-details-tab')).toBeTruthy();
  expect(rowOpened).not.toHaveBeenCalled();
});

it('somebody who is not a contact: the card says untrusted, and Trust adds them and shows the full card', async () => {
  const addContact = vi.spyOn(User, 'addContact').mockResolvedValue(noa());
  render(<ContactName contact={{ name: 'Noa Levi', user_id: 'hub-noa', email: 'noa@local.test' }} />);
  fireEvent.click(screen.getByTestId('person-name'));

  expect(screen.getByTestId('contact-stranger')).toBeTruthy();
  expect(addContact).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId('contact-stranger-trust'));
  await waitFor(() => expect(screen.getByTestId('contact-details-tab')).toBeTruthy());
  expect(addContact).toHaveBeenCalledWith({
    name: 'Noa Levi',
    user_id: 'hub-noa',
    email: 'noa@local.test',
    trusted: true,
  });
});

it('plain text when there is no card to open: a bare name, the viewer, a runtime with no address book', () => {
  const { rerender } = render(<ContactName contact={{ name: 'Noa Levi' }} />);
  expect(screen.queryByTestId('person-name')).toBeNull();
  expect(screen.getByText('Noa Levi')).toBeTruthy();

  rerender(<ContactName contact={{ name: 'Me', user_id: 'me' }} />);
  expect(screen.queryByTestId('person-name')).toBeNull();

  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, localFiles: false });
  rerender(<ContactName contact={{ name: 'Noa Levi', user_id: 'hub-noa' }} />);
  expect(screen.queryByTestId('person-name')).toBeNull();
});

it('several people in one label: the label opens the list of them, and an entry opens that person’s card', async () => {
  state.contacts = [noa()];
  state.members = [
    { user_id: 'hub-noa', name: 'Noa Levi', email: 'noa@local.test' },
    { user_id: 'me', name: 'Me', email: 'me@local.test' },
  ];
  const rowOpened = vi.fn();
  render(
    <div onClick={rowOpened}>
      <PeopleMenu
        conversation={new Conversation({ id: '44444444-4444-4444-8444-444444444444', channel: 'flowpad' })}
        typeId={null}
      >
        Noa Levi, Me
      </PeopleMenu>
    </div>,
  );
  const trigger = screen.getByTestId('people-menu-trigger');
  fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
  fireEvent.keyDown(trigger, { key: 'Enter' });
  const items = await screen.findAllByTestId('people-menu-item');
  expect(items.map((i) => i.textContent)).toEqual(['NLNoa Levinoa@local.test', 'MEMeme@local.testyou']);

  fireEvent.click(items[0]);
  await waitFor(() => expect(screen.getByTestId('contact-details-tab')).toBeTruthy());
  expect(rowOpened).not.toHaveBeenCalled();
});

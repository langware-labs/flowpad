/**
 * A person's name opens their contact card wherever it is drawn. Somebody who is not a contact yet is an
 * untrusted person: the card offers Trust, which adds them, and then it is the full card.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Conversation, dataContext, User } from '@sdk';

const state = vi.hoisted(() => ({ contacts: [] as unknown[], members: [] as unknown[] }));
vi.mock('@src/components/contact-picker/use-contacts', () => ({ useContacts: () => ({ contacts: state.contacts }) }));
vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: state.members }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: null }) }));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  useChannelAttribution: () => ({
    attributionForConversation: (c: { channel?: string }) => (c.channel === 'flowpad' ? null : c.channel),
    attributionForChannel: (c: string) => c,
  }),
  SourceChip: ({ attribution }: { attribution: string }) => <i>{attribution}</i>,
  channelLabel: (c: string) => c,
}));
vi.mock('@src/components/stakeholders/StakeholderProjects', () => ({ StakeholderProjects: () => null }));
const openDock = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock }, currentDock: null }) }));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => ({ cloudUser: { id: 'me', email: 'me@local.test', name: 'Me' } }),
}));

import { PeopleMenu } from '@src/components/contacts/PeopleMenu';
import { ContactName } from '@src/components/contacts/ContactName';

const noa = () =>
  new User({ id: '22222222-2222-4222-8222-222222222222', user_id: 'hub-noa', name: 'Noa Levi', trusted: true });

const wrap = (el: ReactElement) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{el}</QueryClientProvider>
);
const render = (el: ReactElement) => {
  const view = renderBare(wrap(el));
  return { ...view, rerender: (next: ReactElement) => view.rerender(wrap(next)) };
};

beforeEach(() => {
  vi.spyOn(User.prototype, 'conversations').mockResolvedValue([]);
  vi.spyOn(User, 'conversationsWith').mockResolvedValue([]);
});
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
  expect(screen.getByTestId('contact-details')).toBeTruthy();
  expect(rowOpened).not.toHaveBeenCalled();
});

it('somebody who is not a contact: the card says untrusted, and Trust adds them and shows the full card', async () => {
  const addContact = vi.spyOn(User, 'addContact').mockResolvedValue(noa());
  render(<ContactName contact={{ name: 'Noa Levi', user_id: 'hub-noa', email: 'noa@local.test' }} />);
  fireEvent.click(screen.getByTestId('person-name'));

  expect(screen.getByTestId('contact-stranger')).toBeTruthy();
  expect(addContact).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId('contact-stranger-trust'));
  await waitFor(() => expect(screen.getByTestId('contact-details')).toBeTruthy());
  expect(addContact).toHaveBeenCalledWith({
    name: 'Noa Levi',
    user_id: 'hub-noa',
    email: 'noa@local.test',
    trusted: true,
  });
});

it('plain text when there is no card to open: a bare name, a runtime with no address book', () => {
  const { rerender } = render(<ContactName contact={{ name: 'Noa Levi' }} />);
  expect(screen.queryByTestId('person-name')).toBeNull();
  expect(screen.getByText('Noa Levi')).toBeTruthy();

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
  await waitFor(() => expect(screen.getByTestId('contact-details')).toBeTruthy());
  expect(rowOpened).not.toHaveBeenCalled();
});

it("a contact's card: where the two talk, on every channel, and a row opens the conversation", async () => {
  const sent = Array.from({ length: 11 }, (_, i) => ({
    type: 'conversation',
    id: `44444444-4444-4444-8444-4444444444${10 + i}`,
    title: i ? `Talk ${i}` : 'Launch plan',
    channel: i ? 'whatsapp' : 'flowpad',
  }));
  const talks = vi.spyOn(User.prototype, 'conversations').mockResolvedValue(sent.map((row) => new Conversation(row)));
  state.contacts = [noa()];
  render(<ContactName contact={{ name: 'Noa Levi', user_id: 'hub-noa' }} />);
  fireEvent.click(screen.getByTestId('person-name'));

  const list = screen.getByTestId('contact-conversations');
  const first = await within(list).findByTestId(`contact-conversation-${sent[0].id}`);
  expect(first.textContent).toBe('flowpadLaunch plan');
  expect(within(list).queryByText('Talk 10')).toBeNull();
  fireEvent.click(within(list).getByTestId('contact-conversations-all'));
  await waitFor(() => expect(within(list).getByText('Talk 10')).toBeTruthy());
  expect(talks).toHaveBeenLastCalledWith(undefined);

  fireEvent.click(first);
  expect(openDock).toHaveBeenCalledWith(expect.objectContaining({ pointer: expect.stringContaining(sent[0].id) }));
  await waitFor(() => expect(screen.queryByTestId('contact-dialog')).toBeNull());
});

it("the user's own card: their accounts, each can be removed; nothing to trust and no conversations", () => {
  const me = new User({ id: '33333333-3333-4333-8333-333333333333', uname: 'local', user_id: 'me', name: 'Typed by me' });
  me.profiles = [{ channel: 'whatsapp', address: '972500000142' }];
  state.contacts = [me];
  const remove = vi.spyOn(User.prototype, 'removeProfile').mockResolvedValue();
  render(<ContactName contact={{ name: 'Me', user_id: 'me' }} />);
  fireEvent.click(screen.getByTestId('person-name'));

  expect(within(screen.getByTestId('contact-dialog')).getByRole('heading', { level: 2 }).textContent, 'the name they typed, not their account\'s').toBe('Typed by me');
  expect(screen.queryByTestId('contact-trusted')).toBeNull();
  expect(screen.queryByTestId('contact-conversations')).toBeNull();
  fireEvent.click(screen.getByTestId('contact-profile-remove'));
  expect(remove).toHaveBeenCalledWith('whatsapp', '972500000142');
});

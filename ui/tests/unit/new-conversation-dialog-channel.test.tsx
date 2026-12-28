/**
 * New conversation: the channel picked beside To.
 *
 * Locked here:
 *  - To lists only the people the picked channel reaches: Flowpad by email or hub id, a mailbox by email, any
 *    other channel by the contact's profile on it.
 *  - Create sends through the picked ACCOUNT (`startWithPerson`), an email with its subject; Flowpad's own send
 *    is not used.
 *  - A channel that only answers is not offered; one that cannot send now is listed and cannot be picked.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { DataSource, User, type DataDriver } from '@sdk';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';

const stable = vi.hoisted(() => ({
  nav: { navigation: { openDock: () => undefined, openDockOnThisPage: vi.fn() } },
  ctx: { project: { id: 'p-oss' }, user: null },
  projects: { projects: [{ id: 'p-oss', displayName: 'flowpad-oss' }] },
  auth: { cloudUser: null, localUser: { name: 'Me' }, user: null },
  sender: { send: vi.fn(), busy: false, error: null, resetDraft: () => undefined },
  startWithPerson: vi.fn(),
  owned: { sources: [] as unknown[], specFor: (() => undefined) as (name: string) => unknown },
  contacts: { contacts: [] as unknown[], refetch: () => undefined },
}));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  startWithPerson: stable.startWithPerson,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => stable.nav }));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => stable.ctx }));
vi.mock('@src/hooks/use-projects', () => ({ useProjects: () => stable.projects }));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => stable.auth,
}));
vi.mock('@src/hooks/use-send-to-conversation', () => ({ useSendToConversation: () => stable.sender }));
vi.mock('@src/components/conversation/SendProgressNotice', () => ({ SendProgressNotice: () => null }));
vi.mock('@src/components/contact-picker/use-contacts', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useContacts: () => stable.contacts,
}));
vi.mock('@src/components/data-sources/use-owned-sources', () => ({
  useOwnedSources: (_: unknown, accepts: (s: unknown, spec: unknown) => boolean) => ({
    ...stable.owned,
    sources: stable.owned.sources.filter((s) => accepts(s, stable.owned.specFor((s as DataSource).provider))),
  }),
}));

const STARTS: Record<string, DataDriver['starts_with']> = {
  gmail: 'email',
  whatsapp: 'address',
  slack: 'address',
  helpdesk: '',
};
const ID: Record<string, string> = Object.fromEntries(
  Object.keys(STARTS).map((name, i) => [name, `550e8400-e29b-41d4-a716-44665544010${i}`]),
);
const source = (provider: string, status: DataSource['status'] = 'active') =>
  new DataSource({ id: ID[provider], name: provider, provider, channel: provider, status, health: 'ok' } as never);
stable.owned.sources = [source('gmail'), source('whatsapp'), source('slack', 'setup'), source('helpdesk')];
stable.owned.specFor = (name) => ({ name, sends: true, starts_with: STARTS[name] });
stable.contacts.contacts = [
  new User({ id: '550e8400-e29b-41d4-a716-446655440001', name: 'Carol', email: 'carol@example.com' } as never),
  new User({
    id: '550e8400-e29b-41d4-a716-446655440002',
    name: 'Cal',
    profiles: [{ channel: 'whatsapp', address: '+15550001111' }],
  } as never),
  new User({
    id: '550e8400-e29b-41d4-a716-446655440003',
    name: 'Cid',
    user_id: '550e8400-e29b-41d4-a716-446655440011',
  } as never),
];

// jsdom has no scrollIntoView; Radix Select scrolls to the picked row as it opens.
Element.prototype.scrollIntoView = vi.fn();

const open = (onClose = vi.fn()) =>
  render(
    <MemoryRouter>
      <NewConversationDialog open onClose={onClose} />
    </MemoryRouter>,
  );
const openChannels = () => fireEvent.keyDown(screen.getByTestId('conversation-channel'), { key: 'Enter' });
const pickChannel = async (channel: string) => {
  openChannels();
  fireEvent.click(await screen.findByTestId(`conversation-channel-${ID[channel]}`));
};
const to = () => screen.getByTestId('participant-input');
const listed = () =>
  ['Carol', 'Cal', 'Cid'].filter((name) =>
    screen.queryAllByRole('button').some((b) => b.textContent?.startsWith(name)),
  );

afterEach(() => {
  cleanup();
  stable.sender.send.mockReset();
  stable.startWithPerson.mockReset();
});

describe('NewConversationDialog — the channel', () => {
  it.each([
    ['flowpad', ['Carol', 'Cid']],
    ['gmail', ['Carol']],
    ['whatsapp', ['Cal']],
  ])('on %s, To lists the people it reaches', async (channel, people) => {
    open();
    if (channel !== 'flowpad') await pickChannel(channel);
    fireEvent.change(to(), { target: { value: 'c' } });
    expect(listed()).toEqual(people);
  });

  it('sends an email from the picked account, with its subject, and opens the conversation', async () => {
    stable.startWithPerson.mockResolvedValue({ id: 'conv-1' });
    const onClose = vi.fn();
    open(onClose);
    await pickChannel('gmail');
    fireEvent.change(to(), { target: { value: 'carol' } });
    fireEvent.keyDown(to(), { key: 'Enter' });
    const subject = screen.getByTestId<HTMLInputElement>('conversation-title-input');
    expect(subject.value).toBe(''); // the receiver reads it: never our own pre-filled title
    fireEvent.change(subject, { target: { value: 'Lunch' } });
    fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'Noon?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(stable.startWithPerson.mock.calls).toEqual([
      [{ channel: 'gmail', address: 'carol@example.com' }, 'Noon?', 'p-oss', { sourceId: ID.gmail, subject: 'Lunch' }],
    ]);
    expect(stable.sender.send).not.toHaveBeenCalled();
  });

  it('keeps somebody picked by email on a mailbox, and lets them go where it cannot reach them', async () => {
    open();
    fireEvent.change(to(), { target: { value: 'carol' } });
    fireEvent.keyDown(to(), { key: 'Enter' });
    await pickChannel('gmail');
    expect(screen.getByTestId('contact-chip-email:carol@example.com')).toBeTruthy();
    await pickChannel('whatsapp');
    expect(screen.queryByTestId('contact-chip-email:carol@example.com')).toBeNull();
    expect(screen.queryByTestId('conversation-title-input')).toBeNull(); // a chat message has no title
  });

  it('offers no channel that only answers, and names why one cannot send now', async () => {
    open();
    openChannels();
    const slack = await screen.findByTestId(`conversation-channel-${ID.slack}`);
    expect(slack.textContent).toContain('Setup required');
    expect(slack.getAttribute('aria-disabled')).toBe('true');
    expect(screen.queryByTestId(`conversation-channel-${ID.helpdesk}`)).toBeNull();
  });

  it('sends text only on a channel: what is attached is refused, never dropped', async () => {
    open();
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [new File(['x'], 'plan.pdf', { type: 'application/pdf' })] } });
    await pickChannel('whatsapp');
    fireEvent.change(to(), { target: { value: 'cal' } });
    fireEvent.keyDown(to(), { key: 'Enter' });
    fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'Hi' } });
    const create = screen.getByRole<HTMLButtonElement>('button', { name: 'Create' });
    expect(screen.getByTestId('channel-pick-reason').textContent).toContain('Send attachments once');
    expect(create.disabled).toBe(true);
    fireEvent.click(screen.getByTitle('plan.pdf').parentElement!.querySelector('button')!);
    expect(create.disabled).toBe(false);
    expect(screen.queryByText('Attachments')).toBeNull();
  });

  it('puts To above the title', () => {
    open();
    const title = screen.getByTestId('conversation-title-input');
    expect(to().compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

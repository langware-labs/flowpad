/**
 * New conversation with somebody known only on a channel.
 *
 * Locked here:
 *  - One person picked on a channel profile: Create sends the first message through that channel
 *    (`startWithPerson`) and opens the conversation it landed in; Flowpad's own send is not used.
 *  - Mixing them with a Flowpad member, or people on two channels: Create is blocked with one reason.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import type { ConversationParticipant } from '@sdk';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';

const stable = vi.hoisted(() => ({
  nav: { navigation: { openDock: () => undefined, openDockOnThisPage: vi.fn() } },
  ctx: { project: { id: 'p-oss' }, user: null },
  projects: { projects: [{ id: 'p-oss', displayName: 'flowpad-oss' }] },
  auth: { cloudUser: null, localUser: { name: 'Me' }, user: null },
  sender: { send: vi.fn(), busy: false, error: null, resetDraft: () => undefined },
  startWithPerson: vi.fn(),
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

const WA: ConversationParticipant = { name: 'Wa Only', email: null, user_id: null, channel: 'whatsapp', address: '+15550001111' };
const TG: ConversationParticipant = { name: 'Tg Only', email: null, user_id: null, channel: 'telegram', address: '@tg' };
const MEMBER: ConversationParticipant = { name: 'Carol', email: 'carol@example.com' };

const open = (initialParticipants: ConversationParticipant[], onClose = vi.fn()) =>
  render(
    <MemoryRouter>
      <NewConversationDialog open onClose={onClose} initialParticipants={initialParticipants} />
    </MemoryRouter>,
  );

afterEach(() => {
  cleanup();
  stable.sender.send.mockReset();
  stable.startWithPerson.mockReset();
});

describe('NewConversationDialog — somebody on a channel', () => {
  it('sends the first message through their channel and opens that conversation', async () => {
    stable.startWithPerson.mockResolvedValue({ id: 'conv-wa-1' });
    const onClose = vi.fn();
    open([WA], onClose);

    fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'Hi there' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(stable.startWithPerson).toHaveBeenCalledTimes(1));
    expect(stable.startWithPerson.mock.calls[0]).toEqual([WA, 'Hi there', 'p-oss']);
    expect(stable.sender.send).not.toHaveBeenCalled();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryByTestId('channel-pick-reason')).toBeNull();
  });

  it.each([
    ['a Flowpad member', [WA, MEMBER]],
    ['two channels', [WA, TG]],
  ])('blocks Create with one reason when mixed with %s', (_, people) => {
    open(people);
    fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'Hi there' } });
    expect(screen.getByTestId('channel-pick-reason').textContent).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Create' }).disabled).toBe(true);
  });
});

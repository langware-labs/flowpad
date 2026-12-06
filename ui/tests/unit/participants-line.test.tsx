/**
 * One participants line for every conversation: a channel conversation's people and a Flowpad
 * roster draw the same way, each with the user's trust in them — and Trust goes through the SDK.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Conversation, dataContext, User } from '@sdk';

const state = vi.hoisted(() => ({ contacts: [] as unknown[], members: [] as unknown[] }));
vi.mock('@src/components/contact-picker/use-contacts', () => ({ useContacts: () => ({ contacts: state.contacts }) }));
vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: state.members }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: null }) }));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  useChannelAttribution: () => ({ attributionForConversation: () => null }),
  SourceChip: () => null,
}));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => ({ cloudUser: { id: 'me' } }),
}));

import { ParticipantsLine } from '@src/components/conversation/ParticipantsLine';
import { UntrustedBadge } from '@src/components/conversation/trust-marks';

const channelConversation = () =>
  new Conversation({
    id: '33333333-3333-4333-8333-333333333333',
    channel: 'gmail',
    channel_spec: { transport: 'source' } as never,
    participants: [
      { channel: 'gmail', address: 'gadi@openrouter.example', name: 'Gadi Cohen' },
      { channel: 'gmail', address: 'Dana@Acme.example', name: 'Dana Levi' },
    ],
  });
const people = () => screen.getAllByTestId('participant');

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.assign(state, { contacts: [], members: [] });
});

describe('ParticipantsLine', () => {
  it('a channel conversation: name and address, a check for a trusted contact, untrusted + Trust for the rest', async () => {
    state.contacts = [
      new User({
        id: '11111111-1111-4111-8111-111111111111',
        trusted: true,
        profiles: [{ channel: 'gmail', address: 'dana@acme.example' }],
      }),
    ];
    const addContact = vi.spyOn(User, 'addContact').mockResolvedValue(new User({}));
    render(<ParticipantsLine conversation={channelConversation()} typeId={null} />);

    const [gadi, dana] = people();
    expect(gadi.textContent).toContain('Gadi Cohen<gadi@openrouter.example>');
    expect(within(gadi).getByTestId('untrusted-badge')).toBeTruthy();
    expect(within(dana).getByTestId('trusted-check')).toBeTruthy();
    expect(within(dana).queryByTestId('trust-button')).toBeNull();

    fireEvent.click(within(gadi).getByTestId('trust-button'));
    await waitFor(() =>
      expect(addContact).toHaveBeenCalledWith({
        name: 'Gadi Cohen',
        channel: 'gmail',
        address: 'gadi@openrouter.example',
        trusted: true,
      }),
    );
  });

  it('a Flowpad conversation draws its roster the same way, and trusts an existing contact in place', async () => {
    const noa = new User({ id: '22222222-2222-4222-8222-222222222222', user_id: 'hub-noa', email: 'noa@local.test' });
    const setTrusted = vi.spyOn(noa, 'setTrusted').mockResolvedValue();
    state.contacts = [noa];
    state.members = [
      { user_id: 'me', name: 'Me', email: 'me@local.test' },
      { user_id: 'hub-noa', name: 'Noa Levi', email: 'noa@local.test' },
    ];
    render(
      <ParticipantsLine
        conversation={new Conversation({ id: '44444444-4444-4444-8444-444444444444', channel: 'flowpad' })}
        typeId={null}
      />,
    );

    const [me, other] = people();
    expect(me.textContent).toContain('you');
    expect(within(me).queryByTestId('untrusted-badge')).toBeNull();
    expect(other.textContent).toContain('Noa Levi<noa@local.test>');
    fireEvent.click(within(other).getByTestId('trust-button'));
    await waitFor(() => expect(setTrusted).toHaveBeenCalledWith(true));
  });

  it('the hub runtime draws the people without trust: it is a fact of the desktop', () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, localFiles: false });
    render(<ParticipantsLine conversation={channelConversation()} typeId={null} />);
    expect(people()).toHaveLength(2);
    expect(screen.queryByTestId('untrusted-badge')).toBeNull();
    expect(screen.queryByTestId('trust-button')).toBeNull();
  });

  it('an untrusted chip with a Trust: pressing it trusts, and never opens the row it sits in', async () => {
    const onTrust = vi.fn().mockResolvedValue(undefined);
    const onRow = vi.fn();
    render(
      <div onClick={onRow}>
        <UntrustedBadge count={1} onTrust={onTrust} />
      </div>,
    );

    expect(screen.getByTestId('untrusted-badge').tagName).toBe('SPAN');
    fireEvent.click(screen.getByTestId('trust-button'));

    await waitFor(() => expect(onTrust).toHaveBeenCalledTimes(1));
    expect(onRow).not.toHaveBeenCalled();
  });
});

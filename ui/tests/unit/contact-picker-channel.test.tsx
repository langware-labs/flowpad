/**
 * Somebody known only on a channel (a WhatsApp number) in the address bar.
 *
 * Locked here:
 *  - Each of their channel profiles is its own row, wearing that channel's icon.
 *  - Where a conversation can be started on the channel (`channelContacts="pick"`), a row adds ONE person
 *    chip keyed `<channel>:<address>`, with the channel's icon on it.
 *  - Anywhere else the rows are shown but not pickable, saying why (an existing conversation is bound to
 *    its own channel).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { participantKey, User, type ConversationParticipant } from '@sdk';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';

const WA = new User({
  id: '550e8400-e29b-41d4-a716-446655440011',
  name: 'Wa Only',
  profiles: [
    { channel: 'whatsapp', address: '+15550001111' },
    { channel: 'telegram', address: '@waonly' },
  ],
} as never);

vi.mock('@src/components/contact-picker/use-contacts', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useContacts: () => ({ contacts: [WA], refetch: () => undefined }),
}));
vi.mock('@src/components/contact-picker/use-contacts-groups', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useContactsGroups: () => ({ groups: [] }),
}));
vi.mock('@src/components/conversation/channel-attribution', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useChannelAttribution: () => ({
    attributionForChannel: (channel: string) => ({ icon: () => null, badge: null, label: channel === 'whatsapp' ? 'WhatsApp' : 'Telegram' }),
  }),
}));

function Harness({ channelContacts }: { channelContacts?: 'pick' | 'disabled' }) {
  const [value, setValue] = useState<ConversationParticipant[]>([]);
  return (
    <MemoryRouter>
      <ContactPicker value={value} onChange={setValue} channelContacts={channelContacts} />
      <output data-testid="picked">{value.map(participantKey).join(',')}</output>
    </MemoryRouter>
  );
}

afterEach(cleanup);

describe('ContactPicker — somebody known only on a channel', () => {
  it('offers each profile with its channel icon, and a pick is one chip on that channel', () => {
    render(<Harness channelContacts="pick" />);
    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'wa' } });

    const wa = screen.getByTestId(`contact-profile-option-${WA.id}-whatsapp`);
    expect(screen.getByTestId(`contact-profile-option-${WA.id}-telegram`)).toBeTruthy();
    expect(wa.querySelector('[data-chip-type="source"]')?.getAttribute('title')).toBe('WhatsApp');

    fireEvent.click(wa);
    expect(screen.getByTestId('picked').textContent).toBe('whatsapp:+15550001111');
    const chip = screen.getByTestId('contact-chip-whatsapp:+15550001111');
    expect(chip.querySelector('[data-chip-type="source"]')?.getAttribute('title')).toBe('WhatsApp');
  });

  it('shows the profiles but does not let them be picked where no channel conversation can start', () => {
    render(<Harness />);
    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'wa' } });

    const wa = screen.getByTestId(`contact-profile-option-${WA.id}-whatsapp`);
    expect(wa.hasAttribute('disabled')).toBe(true);
    expect(wa.textContent).toContain('WhatsApp only');
    fireEvent.click(wa);
    expect(screen.getByTestId('picked').textContent).toBe('');
  });
});

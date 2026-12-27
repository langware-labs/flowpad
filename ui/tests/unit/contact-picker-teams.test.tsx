/**
 * A whole team in the address bar (New conversation, a share).
 *
 * Locked here:
 *  - Typing a team's name offers the team.
 *  - Picking it adds ONE chip keyed `team-<id>` — the team joins as one member and
 *    its people follow it; it is never expanded into them, and no roster is read.
 *  - A team already picked is not offered again.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { participantKey, type ConversationParticipant } from '@sdk';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';

const TEAM_ID = '550e8400-e29b-41d4-a716-446655440001';

const sdk = vi.hoisted(() => ({ getMembers: vi.fn() }));
vi.mock('@sdk', async (importOriginal) => ({ ...(await importOriginal<object>()), getMembers: sdk.getMembers }));
vi.mock('@src/components/contact-picker/use-contacts', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useContacts: () => ({ contacts: [], refetch: () => undefined }),
}));
vi.mock('@src/components/contact-picker/use-contacts-groups', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useContactsGroups: () => ({ groups: [] }),
}));
// The hub teams the desk knows the user is in.
const TEAM_ROWS = [{ id: TEAM_ID, name: 'initech', remote: true }];
vi.mock('@src/hooks/entity-hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useEntitiesQuery: (_req: unknown, opts?: { enabled?: boolean }) => ({ data: opts?.enabled ? TEAM_ROWS : [] }),
}));

function Harness({ initial, includeTeams = true }: { initial: ConversationParticipant[]; includeTeams?: boolean }) {
  const [value, setValue] = useState(initial);
  return (
    <MemoryRouter>
      <ContactPicker value={value} onChange={setValue} excludeUserId="hub-me" includeTeams={includeTeams} />
      <output data-testid="picked">{value.map(participantKey).join(',')}</output>
    </MemoryRouter>
  );
}

afterEach(() => {
  cleanup();
  sdk.getMembers.mockReset();
});

describe('ContactPicker — teams', () => {
  it('adds the team as one chip next to a person, reading no roster', async () => {
    render(<Harness initial={[{ email: 'carol@example.com', name: 'Carol' }]} />);

    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'ini' } });
    fireEvent.click(await screen.findByTestId(`contact-team-option-${TEAM_ID}`));

    expect(screen.getByTestId('picked').textContent).toBe(`email:carol@example.com,team-${TEAM_ID}`);
    expect(sdk.getMembers).not.toHaveBeenCalled();
  });

  it('does not add a team twice', async () => {
    render(<Harness initial={[]} />);
    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'ini' } });
    fireEvent.click(await screen.findByTestId(`contact-team-option-${TEAM_ID}`));
    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'ini' } });
    const option = await screen.findByTestId(`contact-team-option-${TEAM_ID}`);
    expect(option.hasAttribute('disabled')).toBe(true);
  });

  it('offers no teams unless the surface asks for them', () => {
    render(<Harness initial={[]} includeTeams={false} />);
    fireEvent.change(screen.getByTestId('contact-input'), { target: { value: 'ini' } });
    expect(screen.queryByTestId(`contact-team-option-${TEAM_ID}`)).toBeNull();
  });
});

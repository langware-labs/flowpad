/**
 * 2026-12-15: the hub was slow and an open ticket stayed blank -- both sides -- until the hub said whether the
 * ticket has a team conversation, though the ticket's own messages were already on the machine.
 */
import { useEffect } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ConversationEmbed } from '@src/components/conversation/ConversationView';

const hub = vi.hoisted(() => ({ answerTeam: (() => {}) as (id: string | null) => void }));

vi.mock('@sdk', async (original) => ({
  ...(await original<object>()),
  teamConversationOf: () => new Promise<string | null>((resolve) => (hub.answerTeam = resolve)),
  teamCandidatesOf: () => new Promise(() => {}),
  ticketViewed: () => new Promise(() => {}),
}));
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useAuth: () => ({ cloudUser: null }),
}));
vi.mock('@src/components/conversation/MessageComposer', () => ({ MessageComposer: () => null }));
vi.mock('@src/components/conversation/MembersAvatarStack', () => ({ MembersAvatarStack: () => null }));

const TICKET = '3d9a4c1e-5b27-4f60-8e13-a6c2d84b7f05';
const TEAM = '7c1f0f52-6f0e-4b57-9a55-0d7c2f3f7b10';
/** Each conversation's messages, already stored on this machine. */
const STORED: Record<string, { key: string; sortAt: number; activity: null }[]> = {
  [TICKET]: [
    { key: 'the app crashed', sortAt: 10, activity: null },
    { key: 'looking into it', sortAt: 30, activity: null },
  ],
  [TEAM]: [{ key: 'seen this before', sortAt: 20, activity: null }],
};
vi.mock('@src/components/conversation/ConversationView', () => ({
  ConversationView: ({ conversationId, embed }: { conversationId: string; embed: ConversationEmbed }) => {
    const { onFeed, place } = embed;
    useEffect(() => {
      onFeed({
        items: STORED[conversationId],
        hasOlder: false,
        loadOlder: async () => {},
        loaded: true,
        requester: null,
      });
    }, [conversationId, onFeed]);
    return STORED[conversationId].map(({ key }) => (
      <div key={key} style={place(key)}>
        {key}
      </div>
    ));
  },
}));

import { TicketPage } from '@src/components/conversation/TicketPage';

afterEach(cleanup);

/** The row a message is drawn on; '' while it is hidden. */
const rowsOf = (...texts: string[]) => texts.map((text) => screen.getByText(text).style.gridRow);

it('shows the ticket while the hub has not answered about its team side, then adds the notes in place', async () => {
  render(<TicketPage conversationId={TICKET} />);
  expect(rowsOf('the app crashed', 'looking into it')).toEqual(['1', '2']);
  expect(screen.queryByTestId('ticket-team-empty')).toBeNull(); // not known yet, so not said

  hub.answerTeam(TEAM);
  await screen.findByText('seen this before');
  expect(rowsOf('the app crashed', 'seen this before', 'looking into it')).toEqual(['1', '2', '3']);
});

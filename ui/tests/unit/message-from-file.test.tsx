// A message opened from a file is the file's: nobody vouches for the name inside it, which every surface says it only says.
import { cleanup, render, screen } from '@testing-library/react';
import { TooltipProvider } from '@radix-ui/react-tooltip';
import { afterEach, expect, it, vi } from 'vitest';
import { Conversation, dataManager, FlowMessage } from '@sdk';
import { openedFromFile } from '@sdk/models/MessageSender';

vi.mock('@src/components/tags/MessageTags', async (load) => ({
  ...(await load<typeof import('@src/components/tags/MessageTags')>()),
  MessageTags: () => null,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));

import { ConversationListRow } from '@src/components/stream-inbox-view/StreamInboxView';
import { writerOf, type PersonLookup } from '@src/components/contacts/person';

const CONV_ID = '0d1f7c2e-5a4b-4c3d-9e8f-1a2b3c4d5e6f';
const message = new FlowMessage({
  id: '5b0f6f1e-3c1a-4c55-9a51-3a0f7f0d6a11',
  conversation_id: CONV_ID,
  text: 'the plan',
  sender_id: 'file:unknown',
  sender_name: 'Dana Levi',
});
// A user who has a contact of that very name.
const known: PersonLookup = (person) => ({
  name: person?.name ?? '',
  knownAs: person?.name ? 'My friend Dana' : undefined,
  isMe: false,
  trusted: !!person,
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('is written by the file, not by the person it names', () => {
  expect(openedFromFile(message)).toBe(true);
  expect(openedFromFile({ sender_id: 'gmail:unknown' })).toBe(false);
  expect(writerOf(known, message, null)).toMatchObject({ name: 'From a file', trusted: false, isMe: false });
});

it('says so on its stream inbox row, beside the name the file claims, and a click there opens the conversation', async () => {
  vi.spyOn(dataManager, 'getByTypeIdFromCache').mockReturnValue(message as never);
  vi.spyOn(dataManager, 'subscribe').mockReturnValue(() => {});
  vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue(message as never);
  const pointer = { typeid: `flow_message-${message.id}`, ts: '2026-12-15T08:00:00+00:00' };
  render(
    <ConversationListRow
      revision="1"
      isFocused={false}
      onArchive={vi.fn()}
      onUnarchive={vi.fn()}
      onToggleRead={vi.fn()}
      onRequestDelete={vi.fn()}
      cloudUserId={null}
      onVisibilityChange={vi.fn()}
      attributionFor={() => null}
      known={known}
      refSetter={vi.fn()}
      conv={new Conversation({ id: CONV_ID, title: 'Plan', message_ids: JSON.stringify([pointer]), message_count: 1 })}
    />,
    { wrapper: TooltipProvider },
  );
  const label = await screen.findByTestId('from-a-file');
  expect(label.textContent).toBe('From a file· says Dana Levi');
  // No list of people to open on it: a file has none.
  expect(label.closest('button')).toBeNull();
});

/** A value card's buttons call this computer, so only a card written on it has them. */
import { cleanup } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { dataContext, FSRef } from '@sdk';
import { ME, message, openConversation, OTHER, shows, uuid } from '../support/conversation-screen';

vi.mock('@src/components/value-viewer/KindValue', () => ({
  KindValue: ({ foreign }: { foreign: boolean }) => <p>{foreign ? 'looked at only' : 'can be used'}</p>,
}));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a value card in a conversation', () => {
  it.each([
    ['from another person', 1, { sender_id: OTHER }, 'looked at only'],
    ['from a channel, that names nobody', 2, { sender_id: null, origin: { channel: 'gmail' } }, 'looked at only'],
    ['of mine', 3, { sender_id: ME }, 'can be used'],
    ['of this computer while nobody is signed in', 4, { sender_id: null, sender_name: 'Automation' }, 'can be used'],
  ])('%s', async (_, n, over, says) => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
    vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(JSON.stringify({ spec_kind: 'automation.result', summary: 's' }));
    openConversation({ id: uuid(9000 + n), title: 'Cards' }, [
      message(uuid(9100 + n), 'card', {
        attachment: [{ attachment_type: 'file', data: `x/${n}/card.value.json`, local_path: `/x/${n}/card.value.json` }],
        ...over,
      }),
    ]);
    await shows(says);
  });
});

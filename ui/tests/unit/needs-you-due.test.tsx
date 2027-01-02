/** What a reminder brought back is on top of its list, whatever was done with it meanwhile, until it is opened. */
import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ waiting: [] as unknown[], byId: [] as { id: string }[] }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: h.waiting }) }));
vi.mock('@src/components/entity-batch/EntityBatchHydrator', () => ({
  useEntityBatchState: (_type: string, ids: string[]) => ({ data: h.byId.filter(({ id }) => ids.includes(id)), settled: true }),
}));
vi.mock('@src/components/stream-inbox-view/MembershipInvitations', () => ({ useUnthreadedInvites: () => [] }));
vi.mock('@src/hooks/use-my-email', () => ({ useMyEmail: () => 'me@x.com' }));
vi.mock('@src/components/contacts/person', () => ({
  usePeople: () => null,
  writerOf: (_known: unknown, message: { sender_name: string }) => ({ name: message.sender_name }),
}));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  SourceChip: () => null,
  useChannelAttribution: () => ({ attributionForConversation: () => null }),
}));
vi.mock('@src/components/needs-you/use-say', () => ({ useSay: () => vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useNavigationActions: () => ({ openDock: vi.fn() }) }));

import { Conversation, FlowMessage, NeedsYouMark } from '@sdk';
import { useMessageItems } from '@src/components/needs-you/message-items';

const message = (sender_name: string, created_date: string) =>
  new FlowMessage({ id: crypto.randomUUID(), sender_name, text: 'hi', created_date } as never);
const thread = (needs_you_message: string | null) => new Conversation({ id: crypto.randomUUID(), needs_you_message } as never);
const NO_IDS: never[] = [];
const NOW = new Date('2027-01-02T12:00:00Z');

it('a message that was read since comes back on top, and opening it ends that', () => {
  const [fresh, old] = [message('Yossi', '2027-01-02T11:00:00Z'), message('Dana', '2027-01-01T09:00:00Z')];
  const [waits, read] = [thread(String(fresh.id)), thread(null)];
  h.waiting = [waits];
  h.byId = [fresh, old, read] as never;
  const mark = new NeedsYouMark({ target: `conversation-${read.id}`, basis: String(old.id), due: true });
  const ended = vi.spyOn(mark, 'delete').mockResolvedValue();
  const names = (due: boolean) => {
    mark.due = due;
    const marks = new Map([[mark.target ?? '', mark]]);
    return renderHook(() => useMessageItems(marks, NOW, NO_IDS, NO_IDS)).result.current;
  };

  expect(names(false).map(({ name }) => name)).toEqual(['Yossi']);
  const items = names(true);
  expect(items.map(({ name }) => name)).toEqual(['Dana', 'Yossi']);
  expect(items[1].seen).toBeUndefined();
  items[0].seen?.();
  expect(ended).toHaveBeenCalledOnce();
});

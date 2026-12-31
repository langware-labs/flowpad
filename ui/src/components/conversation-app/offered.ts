import type { AppAction } from '@sdk/apps/conversation-app';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';

const sentAt = (m: FlowMessage) => new Date(m.sent_at ?? m.created_date ?? 0).getTime();

/** The newest MARKED message this account wrote — what an action's `done_mark` reads. A plain comment
 * or an assignment after an approval does not take the approval back, so unmarked messages are skipped. */
function newestOurs(messages: ReadonlyArray<FlowMessage>, selfIds: ReadonlyArray<string | null | undefined>) {
  let newest: FlowMessage | null = null;
  for (const m of messages) {
    if (m.mark && authoredBy(senderOf(m), selfIds) && (!newest || sentAt(m) > sentAt(newest))) newest = m;
  }
  return newest;
}

/**
 * What of `actions` a conversation offers now, wherever they are drawn. Each says whether it belongs to an open or an
 * ended conversation (`when`, open unless it says). One whose `done_mark` is the mark on the newest message we sent
 * ("approved") is done instead of a button.
 */
export function offered(
  actions: readonly AppAction[],
  ended: boolean,
  messages: ReadonlyArray<FlowMessage>,
  selfIds: ReadonlyArray<string | null | undefined>,
): AppAction[] {
  const here = actions.filter(({ when = 'open' }) => when === 'any' || when === (ended ? 'ended' : 'open'));
  const ours = here.some((a) => a.done_mark) ? newestOurs(messages, selfIds) : null;
  const mark = ours?.mark;
  return here.map((a) =>
    mark && a.done_mark === mark.key ? { ...a, done: { label: mark.label, at: new Date(sentAt(ours)).toISOString() } } : a,
  );
}

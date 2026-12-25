import type { AppConversation, AppMessage, MessagesBatch } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';

/** Who is looking, and what the people of the conversation are called. */
export interface Viewer {
  selfIds: ReadonlyArray<string | null | undefined>;
  nameOf: (message: FlowMessage) => string;
}

/** A message as an app reads it: named fields only, never the row (`ts_sdk/src/apps/conversation-app.ts`). */
export function appMessage(m: FlowMessage, { selfIds, nameOf }: Viewer): AppMessage {
  const at = new Date(m.sent_at ?? m.created_date ?? 0);
  return {
    id: m.id ?? '',
    text: m.text ?? '',
    sender_id: m.sender_id ?? '',
    sender_name: nameOf(m),
    mine: authoredBy(senderOf(m), selfIds),
    at: Number.isNaN(at.getTime()) ? '' : at.toISOString(),
    kind: m.kind ?? '',
    mark: m.mark ?? null,
    entities: m.sharedContextEntities?.map(String) ?? [],
    issue: m.issue_reply ?? null,
    it_request: m.it_request ?? null,
    it_reply: m.it_reply ?? null,
  };
}

const appConversation = (c: Conversation): AppConversation => ({
  id: c.id ?? '',
  title: c.title ?? '',
  kind: c.kind ?? '',
  ended: !!c.ended_at,
  actions: c.channel_spec?.actions ?? [],
});

/**
 * What one app already has, so it is sent only what moved. A row is compared by what the app reads of it: a
 * message is edited in place, and most of its changes (a delivery receipt) are nothing to an app.
 */
export class AppFeed {
  private sent: Map<string, string> | null = null;
  private facts = '';

  /** The app's document loaded again: it has nothing. */
  reset(): void {
    this.sent = null;
  }

  /** The messages the app has. */
  get ids(): ReadonlySet<string> {
    return new Set(this.sent?.keys());
  }

  /** The batch that brings the app up to date, or null when it is. */
  next(conversation: Conversation, messages: readonly FlowMessage[], viewer: Viewer): MessagesBatch | null {
    const reset = this.sent === null;
    const before = this.sent ?? new Map<string, string>();
    const now = new Map<string, string>();
    const changed: AppMessage[] = [];
    for (const row of messages) {
      const message = appMessage(row, viewer);
      const said = JSON.stringify(message);
      now.set(message.id, said);
      if (before.get(message.id) !== said) changed.push(message);
    }
    const removed = [...before.keys()].filter((id) => !now.has(id));
    const about = appConversation(conversation);
    const facts = JSON.stringify(about);
    if (!reset && !changed.length && !removed.length && facts === this.facts) return null;
    this.sent = now;
    this.facts = facts;
    return { conversation: about, reset, changed, removed };
  }
}

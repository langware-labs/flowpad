import type { AppConversation, AppMessage, MessagesBatch } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import { AttachmentType, attachmentFileName, isAttachmentMissing, messageKind, type FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';
import type { TypeId } from '@sdk/models/TypeId';

/** Who is looking, and how the screen that shows the conversation reads a message. */
export interface Viewer {
  selfIds: ReadonlyArray<string | null | undefined>;
  nameOf: (message: FlowMessage) => string;
  /** The entities it carries, without what every message carries. */
  entitiesOf: (message: FlowMessage) => TypeId[];
}

/** The files of a message that are on this computer, by name. */
const filesHere = (m: FlowMessage) =>
  (m.attachment ?? [])
    .filter((a) => a.attachment_type === AttachmentType.FILE && (a.local_path || m.body_downloaded) && !isAttachmentMissing(m, a))
    .map(attachmentFileName);

/** A message as an app reads it: named fields only, never the row (`ts_sdk/src/apps/conversation-app.ts`). */
export function appMessage(m: FlowMessage, { selfIds, nameOf, entitiesOf }: Viewer): AppMessage {
  const at = new Date(m.sent_at ?? m.created_date ?? 0);
  return {
    id: m.id ?? '',
    text: m.text ?? '',
    sender_id: m.sender_id ?? '',
    sender_name: nameOf(m),
    mine: authoredBy(senderOf(m), selfIds),
    at: Number.isNaN(at.getTime()) ? '' : at.toISOString(),
    kind: messageKind(m) ?? '',
    files: filesHere(m),
    mark: m.mark ?? null,
    entities: entitiesOf(m).map(String),
    issue: m.issue_reply ?? null,
    it_request: m.it_request ?? null,
    it_reply: m.it_reply ?? null,
    page_access: m.page_access ?? null,
  };
}

const appConversation = (c: Conversation): AppConversation => ({
  id: c.id ?? '',
  title: c.title ?? '',
  kind: c.kind ?? '',
  source_id: c.channel_source_id ?? '',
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
  private current = '';

  /** The app's document loaded again: it has nothing. */
  reset(): void {
    this.sent = null;
  }

  /** The messages the app has, oldest first. */
  get ids(): ReadonlySet<string> {
    return new Set(this.sent?.keys());
  }

  /** The batch that brings the app up to date, or null when it is. `selected`: the message the person clicked. */
  next(conversation: Conversation, messages: readonly FlowMessage[], viewer: Viewer, selected?: string | null): MessagesBatch | null {
    const reset = this.sent === null;
    const before = this.sent ?? new Map<string, string>();
    const now = new Map<string, string>();
    const changed: AppMessage[] = [];
    const read = messages.map((row) => appMessage(row, viewer)).sort((a, b) => a.at.localeCompare(b.at));
    for (const message of read) {
      const said = JSON.stringify(message);
      now.set(message.id, said);
      if (before.get(message.id) !== said) changed.push(message);
    }
    const removed = [...before.keys()].filter((id) => !now.has(id));
    const about = appConversation(conversation);
    const facts = JSON.stringify(about);
    const current = selected && now.has(selected) ? selected : '';
    if (!reset && !changed.length && !removed.length && facts === this.facts && current === this.current) return null;
    this.sent = now;
    this.facts = facts;
    this.current = current;
    return { conversation: about, reset, changed, removed, current };
  }
}

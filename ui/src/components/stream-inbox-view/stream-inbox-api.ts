import { ActionInfo, Agent, dataManager } from '@sdk';
import { ConnectionManager } from '@sdk/websocket';
import type { ConversationScope, StreamInboxViewMode } from './channel-owner';

export interface StreamInboxGroup {
  id: string;
  /** False when the parent is only context for a matching child. */
  matches: boolean;
  count: number;
  /** Matching child ids, only for expanded groups. */
  children: string[];
  /** A matching child is unread. */
  unread?: boolean;
  recency: string;
}

export interface StreamInboxGroupPage {
  groups: StreamInboxGroup[];
  older: string | null;
  newer: string | null;
  has_older: boolean;
  source_before: string | null;
}

export interface StreamInboxGroupRequest {
  view: StreamInboxViewMode;
  among?: readonly string[];
  source_ids?: readonly string[];
  channels?: readonly string[];
  since?: string;
  before?: string;
  expanded: string[];
}

export function fetchStreamInboxGroups(params: StreamInboxGroupRequest, signal: AbortSignal): Promise<StreamInboxGroupPage> {
  const action = new ActionInfo('stream-inbox-groups', null, null, 'POST');
  action.bodyParameters = { ...params };
  action.abortSignal = signal;
  return dataManager.callAction<StreamInboxGroupRequest, StreamInboxGroupPage>(action);
}

/** Group a conversation under another, move it to another group, or take it out (null). */
export async function groupConversation(conversationId: string, parentId: string | null): Promise<void> {
  const action = new ActionInfo('stream-inbox-group', null, null, 'POST');
  action.bodyParameters = { conversation_id: conversationId, parent_conversation_id: parentId };
  await dataManager.callAction(action);
}

export interface FetchResult {
  created: number;
  ids: string[];
}

export interface UpdateResult {
  id: string;
  is_read: boolean;
  is_archived: boolean;
}

export interface BulkUpdateResult {
  updated: number;
}

/** Mark a single message read/unread or archived/unarchived */
export async function updateMessage(
  messageId: string,
  patch: { is_read?: boolean; is_archived?: boolean },
  agentId?: string,
): Promise<UpdateResult | null> {
  const action = new ActionInfo('stream-inbox-update', 'flow_message', messageId, 'POST');
  action.bodyParameters = { ...patch, ...(agentId ? { agent_id: agentId } : {}) };
  return dataManager.callAction<typeof patch, UpdateResult>(action);
}

export interface OpenResult {
  task_id: string | null;
  conversation_id: string | null;
}

/** Materialize the task for a FlowMessage (downloads bundle if task missing locally). */
export async function openStreamInboxMessage(messageId: string): Promise<OpenResult | null> {
  const action = new ActionInfo('stream-inbox-open', 'flow_message', messageId, 'GET');
  return dataManager.callAction<null, OpenResult>(action);
}

/**
 * Pull new/changed hub messages for ONE conversation into the local store.
 * The backend (`conversation-message-sync`) lists the conversation's child
 * FlowMessages in a single request and refreshes only the stale ones (LWW by
 * updated_date), so the local live query reflects the hub on resolve. Replaces
 * the old per-message backfill loop (one `openStreamInboxMessage` per pointer).
 * `missing`: the messages it is asked for — the hub is not read when all of them are here already.
 */
export async function syncConversationMessages(conversationId: string, agentId?: string, missing?: string[]): Promise<void> {
  const action = new ActionInfo('conversation-message-sync', null, null, 'POST');
  // The route reads only `conversation_id`; scoping there is the hub's authorization.
  action.bodyParameters = { conversation_id: conversationId, ...(missing ? { missing } : {}) };
  await dataManager.callAction(action);
}

/** Bulk mark read / unread / archive — the given messages in one call, or all when `messageIds` is omitted. */
export async function bulkUpdateMessages(
  patch: { is_read?: boolean; is_archived?: boolean },
  agentId?: string,
  messageIds?: string[],
): Promise<BulkUpdateResult> {
  const action = new ActionInfo('stream-inbox-bulk-update', null, null, 'POST');
  action.bodyParameters = {
    ...patch,
    ...(agentId ? { agent_id: agentId } : {}),
    ...(messageIds ? { flow_message_ids: messageIds } : {}),
  };
  const result = await dataManager.callAction<typeof patch, BulkUpdateResult>(action);
  return result ?? { updated: 0 };
}

/** What a whole-StreamInbox search asks for: one text per column of the list, each '' when not asked. */
export interface StreamInboxSearch {
  /** Who wrote in the conversation or is in it, by name or address. */
  from: string;
  /** The conversation's title, or the name of the automation that wrote in it. */
  subject: string;
  /** What `subject` may also mean of an automation (`useAutomationKinds`): what it does, how it ended. */
  automation?: string[];
  /** A message's body. */
  q: string;
}

/**
 * Whole stream-inbox search → the ids of the conversations matching every text given, server-side
 * (`stream-inbox-search`).
 *
 * Not a `$LIKE` entity query: a sender is on the messages, not on the conversation, and under the
 * reference model a channel message's body lives on its SourceItem — the FlowMessage row stores
 * `text: ""` — so a match over the rows here would go blind to every ingested message.
 */
export async function searchStreamInbox(
  search: StreamInboxSearch,
  agentId?: string,
  tags: string[] = [],
): Promise<string[]> {
  const action = new ActionInfo('stream-inbox-search', null, null, 'POST');
  action.bodyParameters = { ...search, ...(tags.length ? { tags } : {}), ...(agentId ? { agent_id: agentId } : {}) };
  const result = await dataManager.callAction<StreamInboxSearch, { conversation_ids?: string[] }>(action);
  return result?.conversation_ids ?? [];
}

/** Re-evaluate a server-owned tag filter when its source rows change, without polling. */
export function watchMessageTags(changed: () => void): () => void {
  const connection = ConnectionManager.getInstance();
  const listener = (typeId: string, _op: string, data: { tags?: string[] } | null) => {
    if (typeId.startsWith('flow_message-') && data?.tags !== undefined) changed();
  };
  connection.on('on_data_op', listener);
  return () => connection.off('on_data_op', listener);
}

export interface LoadOlderResult {
  fetched: number;
  /** No source has anything older to give: what is held is all there is. */
  exhausted: boolean;
}

/**
 * Ask a stream inbox's sources (an owner's, or one source's) for the page of messages older than
 * `before` (`stream-inbox-load-older`). What arrives projects into conversations like any message,
 * and the live page query picks them up — this only asks. An agent's stream inbox is named by `agent_id`,
 * as every stream-inbox action names it; the local user's by nothing.
 */
export async function loadOlderConversations(before: string, scope: ConversationScope): Promise<LoadOlderResult> {
  const action = new ActionInfo('stream-inbox-load-older', null, null, 'POST');
  action.bodyParameters = {
    before,
    ...('sourceId' in scope
      ? { source_id: scope.sourceId }
      : scope.owner.type === Agent.type
        ? { agent_id: scope.owner.id }
        : {}),
  };
  const result = await dataManager.callAction<Record<string, string>, LoadOlderResult>(action);
  return result ?? { fetched: 0, exhausted: true };
}

import {
  Agent,
  Conversation,
  ConversationKind,
  type DataSource,
  EVERY_ROW,
  ExpressionNode,
  QueryFilter,
  QueryRequest,
  TypeId,
  User,
} from '@sdk';
import type { StreamInboxViewMode } from '@src/navigation/DockPointer';

/** The backend's `owner_of` rule (`flow_sdk/stream_inbox/projection.py`), client-side, for a
 *  row written before `owner` existed: the agent its legacy `config.agent_id` names,
 *  else `null` — "the local user's", which the CALLER resolves, so a mount that is
 *  not the local user's never has to know that typeid. */
export function ownerOf(source: Pick<DataSource, 'owner' | 'config'>): string | null {
  if (source.owner) return source.owner;
  const agentId = (source.config as { agent_id?: unknown } | undefined)?.agent_id;
  return typeof agentId === 'string' && agentId ? new TypeId(Agent.type, agentId).toString() : null;
}

/** Whose channels a stream inbox shows: the agent's on an agent stream inbox, else the local
 *  user's — `localUser.id`, not the SDK's `userTypeId`, which is the `@local`
 *  pointer while rows carry the user's real id. Null until that id is known. */
export function channelsOwnerFor(agentId: string | undefined, localUserId: string | undefined): TypeId | null {
  if (agentId) return new TypeId(Agent.type, agentId);
  return localUserId ? new TypeId(User.type, localUserId) : null;
}

/** The conversations a stream inbox lists — a live query the BACKEND filters by owner, so the
 *  browser neither loads every conversation nor narrows them itself. An agent's stream inbox is
 *  exactly what it owns; the local user's also holds rows written before `owner` existed
 *  (unowned — `owner_of`'s rule; a hub runtime's rows carry no owner, so they all match). Every
 *  surface listing the user's conversations builds its request HERE: the same query is the same
 *  cache key, which is what makes opening the stream inbox a warm remount instead of a loading
 *  flash. */
export function streamInboxConversationsRequest(owner: TypeId): QueryRequest {
  // The stream inbox's own latest page (newest first, one page) — so a strip showing its top rows
  // asks the server for a page, not for every conversation.
  return conversationsPageRequest({ owner }, 'all', null);
}

/** The conversations matching `clauses`, newest first, at most `limit` — a list that
 *  shows only its most recent rows asks the server for just those. */
export function recentConversationsRequest(clauses: ExpressionNode[], limit?: number, name?: string): QueryRequest {
  return new QueryRequest({
    type: Conversation.type,
    name,
    query: new QueryFilter({
      match: allOf(clauses) ?? new ExpressionNode(EVERY_ROW),
      order_by: [{ [Conversation.recencyField]: 'desc' }, { id: 'asc' }],
      ...(limit ? { limit } : {}),
    }),
  });
}

/** The clauses AND-ed; no clause matches every row. */
export const allOf = (clauses: ExpressionNode[]): ExpressionNode | undefined =>
  clauses.length ? new ExpressionNode({ op: '$AND', operands: clauses }) : undefined;

function ownerMatch(owner: TypeId): ExpressionNode {
  const owned = new ExpressionNode({ op: '$EQ', operands: ['owner', owner.toString()] });
  if (owner.type === Agent.type) return owned;
  // The user's also holds the tickets of the help desks on this machine: an agent of the desk may own the ticket it
  // answers, and the desk's owner still has to see it arrive.
  return new ExpressionNode({
    op: '$OR',
    operands: [
      owned,
      new ExpressionNode({ op: '$IS_NULL', operands: ['owner'] }),
      new ExpressionNode({ op: '$EQ', operands: ['kind', ConversationKind.HELPDESK] }),
    ],
  });
}

function sourceMatch(sourceId: string): ExpressionNode {
  return new ExpressionNode({ op: '$EQ', operands: ['channel_source_id', sourceId] });
}

/** The conversations that came through ONE data source — what a source's page lists. Backend-filtered on
 *  `channel_source_id` (stamped when a conversation adopts its channel; `flow_sdk/builtin/conversation.py`), so the
 *  page never loads its owner's whole stream inbox to narrow it. One source has one owner, so no owner clause is needed. */
export function sourceConversationsRequest(sourceId: string): QueryRequest {
  return new QueryRequest({ type: Conversation.type, query: new QueryFilter({ match: sourceMatch(sourceId) }) });
}

/** Whether ONE source has a live (not archived, not deleted) conversation: a single row is enough to know. */
export function sourceHasConversationRequest(sourceId: string): QueryRequest {
  return new QueryRequest({
    type: Conversation.type,
    name: `stream-inbox:source-has:${sourceId}`,
    query: new QueryFilter({ match: allOf([sourceMatch(sourceId), ...listed(), notDeleted()]), limit: 1 }),
  });
}

/** Whether the owner has a live conversation on ONE built-in channel (Flowpad, Diagnosis, Automations). */
export function channelHasConversationRequest(owner: TypeId, channel: string): QueryRequest {
  const clauses = [...scopeClauses({ owner, channels: [channel] }), ...listed(), notDeleted()];
  return recentConversationsRequest(clauses, 1, `stream-inbox:channel-has:${owner.toString()}:${channel}`);
}

/** `invites` lists every invite the user received (shares of machines, teams, projects, conversations),
 *  whatever became of it — the record of what was shared, each one openable. */
export type { StreamInboxViewMode };

/** How many conversations one page of a stream inbox shows. */
export const STREAM_INBOX_PAGE_SIZE = 100;

/** Which conversations a page lists: an owner's stream inbox — narrowed to some of its sources when the
 *  channel marks pick them — or one data source's. The narrowing is part of the query, so a filtered page
 *  is N rows of those sources, never N rows the browser then thins out. */
export type ConversationScope =
  | { owner: TypeId; sourceIds?: readonly string[]; channels?: readonly string[] }
  | { sourceId: string };

/** Channels no data source delivers but a mark still narrows to: their conversations carry the channel itself
 *  (``Conversation.channel``). Diagnosis — Diagnose & fix and the help desk it may be reported to — is one. */
export const DIAGNOSIS_CHANNEL = 'diagnosis';
/** Standard Flowpad messages (``conversation_channel.FLOWPAD``); a conversation written before channels were stamped carries none. */
export const FLOWPAD_CHANNEL = 'flowpad';
/** What Flowpad's automations answer (``conversation_channel.AUTOMATIONS``): one conversation per automation. */
export const AUTOMATIONS_CHANNEL = 'automations';
/** The pages on this computer that asked to use Flowpad (``conversation_channel.APP_ACCESS``): one conversation. */
export const APP_ACCESS_CHANNEL = 'app_access';
export const BUILT_IN_CHANNELS: readonly string[] = [FLOWPAD_CHANNEL, DIAGNOSIS_CHANNEL, AUTOMATIONS_CHANNEL, APP_ACCESS_CHANNEL];

/** A scope as a string: what keys a memo or a request on it. */
export const scopeKey = (scope: ConversationScope) =>
  'owner' in scope
    ? [
        scope.owner.toString(),
        [...(scope.sourceIds ?? [])].sort().join(','),
        [...(scope.channels ?? [])].sort().join(','),
      ]
        .join('|')
        .replace(/\|+$/, '')
    : scope.sourceId;

const scopeClauses = (scope: ConversationScope): ExpressionNode[] => {
  if (!('owner' in scope)) return [sourceMatch(scope.sourceId)];
  const clauses = [ownerMatch(scope.owner)];
  // The picked marks: a source's conversations by its id, a built-in channel's by the channel they carry.
  const picked: ExpressionNode[] = [];
  if (scope.sourceIds?.length)
    picked.push(new ExpressionNode({ op: '$IN', operands: ['channel_source_id', [...scope.sourceIds]] }));
  if (scope.channels?.length)
    picked.push(new ExpressionNode({ op: '$IN', operands: ['channel', [...scope.channels]] }));
  // A Flowpad conversation with no channel stamped and no source behind it.
  if (scope.channels?.includes(FLOWPAD_CHANNEL))
    picked.push(
      new ExpressionNode({
        op: '$AND',
        operands: [
          new ExpressionNode({ op: '$IS_NULL', operands: ['channel'] }),
          new ExpressionNode({ op: '$IS_NULL', operands: ['channel_source_id'] }),
        ],
      }),
    );
  if (picked.length === 1) clauses.push(picked[0]);
  else if (picked.length > 1) clauses.push(new ExpressionNode({ op: '$OR', operands: picked }));
  return clauses;
};

/** The stored flag is off, or the row was written before the flag existed. */
const notSet = (field: string) =>
  new ExpressionNode({
    op: '$OR',
    operands: [
      new ExpressionNode({ op: '$EQ', operands: [field, false] }),
      new ExpressionNode({ op: '$IS_NULL', operands: [field] }),
    ],
  });

/** A live row: not archived, and not one only blocked contacts wrote in (`Conversation.is_listed`). */
const listed = () => [notSet('archived'), notSet('blocked')];

const notDeleted = () => new ExpressionNode({ op: '$IS_NULL', operands: ['deleted_at'] });

/** The view's clause, answered by the backend from the projected `archived` / `is_unread`, so a page
 *  is N rows of the view rather than N rows the browser then thins out. */
function viewClauses(view: StreamInboxViewMode, among?: readonly string[]): ExpressionNode[] {
  // Starred is a list of favorites (bookmarks), not a field of the row: the starred ids ride in the
  // query. Archived rows included — a star outlives the archive, as a search hit does.
  // A search's hits are a list of ids too, and span every view the same way.
  if (among || view === 'starred') return [new ExpressionNode({ op: '$IN', operands: ['id', [...(among ?? [])]] })];
  if (view === 'archived') return [notSet('blocked'), new ExpressionNode({ op: '$EQ', operands: ['archived', true] })];
  if (view === 'unread') return [...listed(), new ExpressionNode({ op: '$EQ', operands: ['is_unread', true] })];
  // Every conversation that carries a share, archived or not — the record of what was shared with you.
  if (view === 'invites') return [new ExpressionNode({ op: '$EQ', operands: ['carries_invite', true] })];
  return listed();
}

/** The scope's conversations matching `clauses`, in recency order — the ONE ordering every page and
 *  boundary uses, so Older and Newer always agree on where a page ends. */
function pageQuery(
  scope: ConversationScope,
  clauses: ExpressionNode[],
  direction: 'asc' | 'desc',
  page: { limit: number; offset?: number },
): QueryRequest {
  return new QueryRequest({
    type: Conversation.type,
    query: new QueryFilter({
      // An owner still reads a conversation they deleted on the hub (kept there for audit, `deleted_at`
      // set); it is gone from the Stream Inbox. A row kept here never carries the field.
      match: allOf([...scopeClauses(scope), notDeleted(), ...clauses]),
      order_by: [{ [Conversation.recencyField]: direction }, { id: 'asc' }],
      ...page,
    }),
  });
}

/** One page of a stream inbox, newest first: `before` null is now — the latest page — else the rows
 *  whose newest message is older than it (a keyset, so new arrivals never shift an older page). */
export function conversationsPageRequest(
  scope: ConversationScope,
  view: StreamInboxViewMode,
  before: string | null,
  among?: readonly string[],
  size: number = STREAM_INBOX_PAGE_SIZE,
): QueryRequest {
  const clauses = viewClauses(view, among);
  if (before) clauses.push(new ExpressionNode({ op: '$LT', operands: [Conversation.recencyField, before] }));
  return pageQuery(scope, clauses, 'desc', { limit: size });
}

/** The rows of the page just NEWER than one whose newest row is at `newest`: the `size` rows above it,
 *  oldest first — a keyset (newer than `newest`), never an offset, so a row arriving meanwhile
 *  cannot shift the bound. The last of them bounds the newer page (see `newerPageBefore`); fewer than
 *  a page — or no more past them — means the newer page is now. */
export function newerBoundaryRequest(
  scope: ConversationScope,
  view: StreamInboxViewMode,
  newest: string,
  among?: readonly string[],
  size: number = STREAM_INBOX_PAGE_SIZE,
): QueryRequest {
  return pageQuery(
    scope,
    [...viewClauses(view, among), new ExpressionNode({ op: '$GT', operands: [Conversation.recencyField, newest] })],
    'asc',
    { limit: size },
  );
}

/** The newer page's `before` from the rows `newerBoundaryRequest` read: null (the newer page is now)
 *  unless they are a full page with more past them; else just past the last of them, so the newer page
 *  — rows older than its bound, newest first — is exactly those rows. */
export function newerPageBefore(
  above: { recency?: string | Date | null }[],
  hasMore: boolean,
  size: number = STREAM_INBOX_PAGE_SIZE,
): string | null {
  if (!hasMore || above.length < size) return null;
  const last = above[above.length - 1]?.recency;
  if (!last) return null;
  const at = new Date(last).getTime();
  return Number.isNaN(at) ? null : new Date(at + 1).toISOString();
}

/** The identity a channel mark draws: provider AND channel, because one transport
 *  (`agent`) reaches several channels and wears a different glyph for each. */
export const channelKeyOf = (s: DataSource) => `${s.provider}|${s.channel}`;

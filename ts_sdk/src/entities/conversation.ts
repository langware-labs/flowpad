import { APIEntity, dataManager, registerEntity, type EntityMember } from '../APIEntity';
import { IEntity, EntityMerge } from '../IEntity';
import { ActionInfo } from '../models/ActionInfo';
import { TypeId } from '../models/TypeId';
import { ChannelTransport, type IChannelSpec } from '../models/ChannelSpec';
import type { IChatRoom } from '../models/ChatRoom';
import type { IContactProfile } from '../models/ContactProfile';
import { DockPointerData } from '../models/DockPointer';
import { ConnectionManager, DataOp } from '../websocket';
import { Callable } from '../types';
import { isHubOnly } from '../utils/hub-runtime';
import { ViewType } from '../utils/ui/view-types';
import { ConversationEvents, FlowMessage, type IFlowMessage, type IMessageMark, type ListedFile } from './flow-message';
import { AssetExchange } from './asset-exchange';
import { WebApp } from './micro-app';

export interface ConversationMessage {
  role: string; // "sender" | "recipient" | "bot"
  content: string;
  sender_id: string;
  timestamp: string;
}

/**
 * Parsed conversation pointer: each line of conversation.jsonl is stored as
 * {typeid: "flow_message-<uuid>", ts: "<ISO>"} on disk, but call sites want
 * the bare id + type + ts triple — that's what this getter returns.
 */
/**
 * The newest pointer by `ts`, or null for an empty list. Exported so the
 * surfaces that hold a raw pointer array (the stream inbox list, the recent strip)
 * all share one rule — there must be exactly one definition of "latest" in
 * the app, and it must agree with `Conversation.latest_message_ref()` on the
 * backend, which computes the unread BADGE while this computes the unread ROW.
 *
 * Unparseable timestamps sort oldest, so a corrupt entry can never win.
 */
export function latestPointer(
  pointers: readonly ConversationMessagePointer[] | undefined | null,
): ConversationMessagePointer | null {
  let best: ConversationMessagePointer | null = null;
  let bestAt = -Infinity;
  for (const p of pointers ?? []) {
    const at = Date.parse(p.ts);
    const rank = Number.isNaN(at) ? -Infinity : at;
    if (best === null || rank > bestAt) {
      best = p;
      bestAt = rank;
    }
  }
  return best;
}

/**
 * The message ids a conversation row reads — its first pointer and its latest
 * (`Conversation.latestMessagePointer`) — across `conversations`, deduped and sorted so a batch
 * built from them has a stable key.
 */
export function conversationRowMessageIds(
  conversations: readonly {
    conversationMessageIds?: readonly ConversationMessagePointer[] | null;
    latestMessagePointer?: ConversationMessagePointer | null;
  }[],
): string[] {
  const ids = new Set<string>();
  for (const conv of conversations) {
    const first = conv.conversationMessageIds?.[0]?.id;
    if (first) ids.add(first);
    const latest = (conv.latestMessagePointer ?? latestPointer(conv.conversationMessageIds))?.id;
    if (latest) ids.add(latest);
  }
  return [...ids].sort();
}

export interface ConversationMessagePointer {
  /** Entity id (uuid). */
  id: string;
  /** Entity type (e.g. "flow_message"). */
  type: string;
  /** ISO timestamp the pointer was appended. */
  ts: string;
}

interface RawConversationPointer {
  typeid: string;
  ts: string;
}

export interface ConversationParticipant {
  user_id?: string | null;
  email?: string | null;
  name?: string | null;
  roles?: string[] | null;
  /** Open like `EntityMember`, which this must stay assignable to: extra hub
   *  keys (`status`, `invitation_id`, …) pass through untouched. Without it
   *  Conversation fails its own `APIEntity<Conversation>` constraint. */
  [key: string]: unknown;
}

/** The roles a deployment gets in a conversation: the agent on it reads what is written and may act on it. */
export const DEPLOYMENT_MEMBER_ROLES = ['reader', 'runner'];

/**
 * A deployment as a participant: ONE entry keyed `deployment-<id>`. It has no email and no user id -- the hub
 * adds it as a `principal` and grants the roles to the Identity the agent on its machine signs in as.
 */
export function deploymentParticipant(deploymentId: string, name: string): ConversationParticipant {
  return {
    kind: 'deployment',
    typeid: `deployment-${deploymentId}`,
    name,
    user_id: null,
    email: null,
    roles: [...DEPLOYMENT_MEMBER_ROLES],
  };
}

export function isDeploymentParticipant(p: ConversationParticipant): boolean {
  return p.kind === 'deployment' && typeof p.typeid === 'string' && p.typeid.startsWith('deployment-');
}

/** The deployment a deployment participant stands for, or null for a person. */
export function deploymentTypeIdOf(p: ConversationParticipant): TypeId | null {
  return isDeploymentParticipant(p)
    ? new TypeId('deployment', (p.typeid as string).slice('deployment-'.length))
    : null;
}

/** Mirrors ``flow_sdk.builtin.conversation.ConversationKind`` exactly.
 *  ``helpdesk`` marks a support ticket whose responder identity is masked
 *  behind the project's ``helpdesk.display_name``. Hub-authoritative — never
 *  set client-side. */
export enum ConversationKind {
  DIRECT = 'direct',
  HELPDESK = 'helpdesk',
  /** An agent owner's IT message to its deployments; the hub writes one reply per machine. */
  IT = 'it',
  /** A project's Monitoring channel: one hub message per Issue, kept current by the hub. */
  MONITORING = 'monitoring',
  /** A person's own machine, driven from another device: the conversation with the assistant on it. */
  REMOTE_CONTROL = 'remote_control',
}

/** Mirrors ``flow_sdk.builtin.conversation.ConversationStatus``. Only these two
 *  values exist; the hub rejects anything else. */
export enum ConversationStatus {
  OPEN = 'open',
  CLOSED = 'closed',
}

/** True when a ticket has been settled and no longer awaits an answer. */
export function isClosedConversation(status?: ConversationStatus | string | null): boolean {
  return status === ConversationStatus.CLOSED;
}

/** True when `kind` denotes an IT conversation (an owner's IT message to its deployments). */
export function isItKind(kind?: ConversationKind | string | null): boolean {
  return kind === ConversationKind.IT;
}

/** True when `kind` denotes a project's Monitoring channel (the hub's issue messages). */
export function isMonitoringKind(kind?: ConversationKind | string | null): boolean {
  return kind === ConversationKind.MONITORING;
}

/** True when `kind` denotes a machine's Remote control conversation. */
export function isRemoteControlKind(kind?: ConversationKind | string | null): boolean {
  return kind === ConversationKind.REMOTE_CONTROL;
}

/**
 * A Remote control conversation's title as it is shown: the hub names it `Remote control · <node name>` and a
 * connected machine's node name starts with "@"; the name is shown without it. Any other title is returned as is.
 */
export function remoteControlTitle(title: string | null | undefined): string {
  return (title ?? '').replace(/^(.* · )@/, '$1');
}

/** The computer a Remote control conversation drives, read from the title the hub gave it; '' for any other one. */
export function drivenMachineOf(
  conversation: { kind?: string | null; title?: string | null } | null | undefined,
): string {
  if (!isRemoteControlKind(conversation?.kind)) return '';
  return remoteControlTitle(conversation?.title).split(' · ').slice(1).join(' · ');
}

/** True when `kind` denotes a helpdesk ticket. */
export function isHelpdeskKind(kind?: ConversationKind | string | null): boolean {
  return kind === ConversationKind.HELPDESK;
}

/** The Flowpad user a sender may be (the `contact.sender_candidate` value). */
export interface ISenderCandidate {
  id: string;
  display_name: string;
  email: string;
  reasons: string[];
}

/** A conversation's sender as its row shows them (the `contact.sender` value). */
export interface ISenderContact {
  id: string;
  display_name: string;
  matching: boolean;
  /** The Flowpad user they may be: one, or none. */
  candidates: ISenderCandidate[];
}

export interface IConversation extends IEntity {
  /** How this conversation is interpreted. Defaults to ``direct``; the hub sets
   *  ``helpdesk`` for guest-opened support tickets. */
  kind?: ConversationKind;
  /** The hub stamps it on the 1:1 conversation holding invite messages; the Invites view queries it. */
  carries_invite?: boolean;
  /** Settlement state of a ticket. Hub-authoritative, mirrored locally by
   *  ``settleTicket`` and the hub-metadata upsert. Defaults to ``open``. */
  status?: ConversationStatus;
  /** Local Project FK — receiver picks via the mapping dialog; sender's own
   *  project at send time. Null until the receiver maps. */
  project_id?: string | null;
  /** Cross-machine identity of the *sender's* project. Drives the per-machine
   *  remote→local mapping table. Null on local-origin conversations. */
  remote_project_id?: string | null;
  /** Display name of the sender's project (for the mapping dialog copy). */
  remote_project_name?: string | null;
  message_count?: number;
  /** Files attached across the conversation's messages — the StreamInbox row's paperclip. */
  attachment_count?: number;
  message_ids?: string | null; // JSON-encoded RawConversationPointer[]
  /** The newest message, for a row that keeps no ``message_ids`` log (the hub's). */
  latest_message_id?: string | null;
  latest_message_at?: string | Date | null;
  /** The channel this conversation replies through: ``flowpad`` (Flowpad's own chat) or a
   *  data source channel (``gmail``, ``slack``, ``helpdesk``). Test ``channel_spec``, never this. */
  channel?: string | null;
  /** The channel's traits (chip, transport, attachments), computed by the backend. Absent on a
   *  hub runtime, which has no such projection. */
  channel_spec?: IChannelSpec | null;
  /** The local DataSource feeding this conversation; never leaves the machine. */
  channel_source_id?: string | null;
  /** Someone other than the person answers this channel (an Agent / a deployment); `false` = their own channel. */
  channel_answered?: boolean | null;
  /** Who a channel conversation is with (a phone number, an email address, a chat id) — set when it
   *  starts; private to this machine. */
  address?: string[];
  /** The same people as `address`, each with the name the channel gave. */
  participants?: IContactProfile[];
  /** The room it is held in (a Slack channel, a WhatsApp group), named; absent for email and a one-to-one chat. */
  room?: IChatRoom | null;
  /** Senders with a message held for the user's approval — the StreamInbox row's "N untrusted". */
  untrusted_count?: number;
  /** Everything it received came from contacts the user blocked: the StreamInbox does not list it. */
  blocked?: boolean;
  /** Who wrote it from another channel: their contact, the matcher at work on them, the Flowpad user they may be. */
  sender_contact?: ISenderContact | null;
  /** When the conversation's first message was sent or received. */
  started_at?: string | Date | null;
  /** When it ended: a call hung up, or a thread retired by its channel's timeout. */
  ended_at?: string | Date | null;
  /** Chips its source puts on the whole conversation (a PR's repository, the bot that opened it). */
  marks?: IMessageMark[];
  /** The app this conversation needs, once somebody said so (`assets.need`): what it is called, and the web app it is
   *  on this computer ('' until installed). Mirrors Python `Conversation.required_app`. */
  required_app?: { typeid: string; name: string; local: string } | null;
  /** User-set display title. Set at creation in NewConversationDialog and
   *  shipped through the bundle on cross-user send. */
  title?: string | null;
  /**
   * Conversation-scoped default transfer mode for asset shares. When true, asset
   * shares into this conversation ride as Git-origin metadata (the receiver
   * clones/pulls on an explicit Download) instead of copied bytes. Hub-synced and
   * inherited by later replies from either side; defaults false (copy). The
   * sender opts in per conversation via the Share dialog's Git toggle.
   */
  git_sharing_enabled?: boolean;
  /** Strip-only dismissal timestamp. Recent strip hides the row when set;
   *  auto-revives when a FlowMessage newer than this stamp arrives.
   *  Stream Inbox ignores this field. Null = not dismissed. */
  dismissed_at?: string | Date | null;
  /** Conversation-level archive timestamp. Both Stream Inbox and Recent strip hide
   *  the row when set; auto-revives when a FlowMessage newer than this stamp
   *  arrives. Per-message ``FlowMessage.is_read`` remains independent. */
  archived_at?: string | Date | null;
  plan_sessions_indexed_at?: string | Date | null;
  /** Whose stream inbox lists this conversation — a user or agent typeid string;
   *  null on rows written before the field existed (the local user's). */
  owner?: string | null;
  /** Local grouping only. Independent of the conversation's participants and project. */
  parent_conversation_id?: string | null;
  /** The hub's owner of the conversation (a cloud user id), copied as is. Null on a conversation
   *  that never left this machine (``remote`` false: its owner is this machine's user). */
  initiated_by?: string | null;
  /** Help desk ticket: the staff in it, computed by the hub (masked empty for the requester). */
  picked_up_by?: string[] | null;
  /** Help desk ticket: the hub's word that someone picked it up — all a requester gets. */
  staffed?: boolean | null;
  /** Help desk ticket, for its staff: whether the desk's assistant answers here. A pickup disables it, giving the
   *  ticket back enables it, `setAssistant` changes it. Null: nothing to switch (no assistant on the desk, not staff). */
  assistant_enabled?: boolean | null;
  /** Help desk ticket: since when its requester waits for an answer (ISO time); empty when they do not. */
  waiting_since?: string;
  /** Unread for the local viewer, stamped by the backend (`stream_inbox.recompute_unread`).
   *  Render it; never recompute it. Absent on a hub runtime, which has no such projection. */
  is_unread?: boolean;
  /** How many messages wait for the local viewer (`stream_inbox.conversation_unread_count`),
   *  stamped beside `is_unread` by the same recompute. Render it; never recompute it. */
  unread_count?: number;
  /** `Conversation.is_archived()` stored by the same recompute (auto-revive included), so a paged
   *  stream inbox filters its views in the query. */
  archived?: boolean;
  /** The message this conversation waits for the local viewer with, `""` when it does not
   *  (`stream_inbox.message_needing_you`): what the Messages "needs you" list holds. */
  needs_you_message?: string;
}

/**
 * Declaration merge: `implements IConversation` only CHECKS the class, it adds no
 * members — so every field declared solely on IConversation read as "does not exist
 * on type Conversation", even though `deepAssign` populates them from the wire.
 * This interface makes them part of the class type.
 */
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface Conversation extends EntityMerge<IConversation> {}

@registerEntity
export class Conversation extends APIEntity<Conversation> implements IConversation {
  kind?: ConversationKind;
  carries_invite?: boolean;
  status?: ConversationStatus;
  project_id?: string | null;
  remote_project_id?: string | null;
  remote_project_name?: string | null;
  message_count?: number;
  attachment_count?: number;
  message_ids?: string | null;
  latest_message_id?: string | null;
  latest_message_at?: string | Date | null;
  channel?: string | null;
  channel_spec?: IChannelSpec | null;
  channel_source_id?: string | null;
  /** Someone other than the person answers this channel (an Agent / a deployment); `false` = their own channel. */
  channel_answered?: boolean | null;
  address?: string[];
  participants?: IContactProfile[];
  room?: IChatRoom | null;
  untrusted_count?: number;
  blocked?: boolean;
  sender_contact?: ISenderContact | null;
  started_at?: string | Date | null;
  ended_at?: string | Date | null;
  marks: IMessageMark[];
  required_app: IConversation['required_app'];
  // ``members`` (the hub role roster) is inherited from the Entity base.
  title?: string | null;
  git_sharing_enabled?: boolean;
  dismissed_at?: string | Date | null;
  archived_at?: string | Date | null;
  /** When old plan sessions were last linked into the context (`index-plan-sessions`); null = never. */
  plan_sessions_indexed_at?: string | Date | null;
  owner?: string | null;
  parent_conversation_id?: string | null;
  initiated_by?: string | null;
  picked_up_by?: string[] | null;
  staffed?: boolean | null;
  assistant_enabled?: boolean | null;
  waiting_since?: string;
  is_unread?: boolean;
  unread_count?: number;
  archived?: boolean;
  needs_you_message?: string;
  static type: string = 'conversation';

  constructor(entity: Partial<IConversation> = {}) {
    super(entity);
    this.kind = entity.kind ?? ConversationKind.DIRECT;
    this.carries_invite = entity.carries_invite ?? false;
    this.status = entity.status ?? ConversationStatus.OPEN;
    this.project_id = entity.project_id;
    this.remote_project_id = entity.remote_project_id;
    this.remote_project_name = entity.remote_project_name;
    this.message_count = entity.message_count;
    this.attachment_count = entity.attachment_count;
    this.message_ids = entity.message_ids;
    this.latest_message_id = entity.latest_message_id ?? null;
    this.latest_message_at = entity.latest_message_at ?? null;
    this.channel = entity.channel ?? null;
    this.channel_spec = entity.channel_spec ?? null;
    this.channel_source_id = entity.channel_source_id ?? null;
    this.channel_answered = entity.channel_answered ?? null;
    this.address = entity.address ?? [];
    this.participants = entity.participants ?? [];
    this.room = entity.room ?? null;
    this.untrusted_count = entity.untrusted_count ?? 0;
    this.blocked = entity.blocked ?? false;
    this.sender_contact = entity.sender_contact ?? null;
    this.started_at = entity.started_at ?? null;
    this.ended_at = entity.ended_at ?? null;
    this.marks = entity.marks ?? [];
    this.required_app = entity.required_app ?? null;
    this.title = entity.title;
    this.git_sharing_enabled = entity.git_sharing_enabled ?? false;
    this.dismissed_at = entity.dismissed_at ?? null;
    this.archived_at = entity.archived_at ?? null;
    this.plan_sessions_indexed_at = entity.plan_sessions_indexed_at ?? null;
    this.owner = entity.owner ?? null;
    this.parent_conversation_id = entity.parent_conversation_id ?? null;
    this.initiated_by = entity.initiated_by ?? null;
    this.picked_up_by = entity.picked_up_by ?? [];
    this.staffed = entity.staffed ?? false;
    this.assistant_enabled = entity.assistant_enabled ?? null;
    this.waiting_since = entity.waiting_since ?? '';
    this.is_unread = entity.is_unread;
    this.unread_count = entity.unread_count;
    this.archived = entity.archived;
    this.needs_you_message = entity.needs_you_message;
  }

  /**
   * A conversation's user-facing label is its `title` (set at creation, edited
   * in the header, renamed via the hub). `name` is a generated
   * `conversation-<id>` placeholder, so the generic `defaultDisplayName` chain
   * (which ranks `name` first) would surface the id. Override to prefer `title`;
   * returning null when untitled defers to the chain (→ name / participants).
   * This is what makes the tab chip — and every `displayName` consumer — read
   * the subject instead of the placeholder.
   */
  getDisplayName(): string | null {
    return this.title?.trim() || null;
  }

  /**
   * Called by the store when the backend pushes an entity update
   * (castAndDeepAssign runs this hook, then deepAssign on what's left).
   *
   * The roster (``members``) is a full server-authoritative snapshot — it must
   * REPLACE, not merge. ``deepAssign`` recurses into arrays and merges them by
   * index, never shrinking the target, so a member leaving would leave a stale
   * tail entry ([A,B] + wire [B] → [B,B]). Assign the wire value wholesale here
   * and strip it from the payload so the following deepAssign skips it. (Same
   * pattern AgenticProcess uses for ``queue``.)
   * @internal
   */
  protected onEntityUpdate(data: Partial<IConversation>): void {
    if ('members' in data) {
      const roster = data.members;
      this.members = Array.isArray(roster) ? roster.map((p) => ({ ...(p as EntityMember) })) : roster;
      delete data.members;
    }
  }

  // NOTE: FE-side project chip projection moved server-side. The backend's
  // ``Entity.get_implicit_private_context_entities`` projects project_id
  // for every entity that has one; the merged ``private_context_entities``
  // arrives over the wire ready to render.

  /** Always open conversations in the conversation view — every entry point
   *  (stream inbox, recent strip, chips, deep links) lands on the same URL. */
  override get dockPointer(): DockPointerData {
    if (!this.id) return new DockPointerData(ViewType.STREAM_INBOX);
    return new DockPointerData(ViewType.CONVERSATION, this.id);
  }

  /** A conversation on an outside channel (WhatsApp, Slack, email…), mirrored here: its people are on that
   *  channel, not on the Flowpad roster, and a reply leaves through its data source. Flowpad's own chat is not. */
  get isChannel(): boolean {
    return this.channel_spec?.transport === ChannelTransport.Source;
  }

  /** The automation (a trigger's id) this conversation belongs to, or null. Mirrors Python `trigger_id_of`. */
  get automationId(): string | null {
    const source = this.channel_source_id ?? '';
    return source.startsWith('trigger-') ? source.slice('trigger-'.length) : null;
  }

  /** Link the plan sessions that predate the conversation's `PLAN_ROLE` link (`index-plan-sessions`).
   *  Runs once per conversation: the backend stamps `plan_sessions_indexed_at` and the row update arrives
   *  over the socket. */
  async indexPlanSessions(): Promise<void> {
    if (!this.id || this.plan_sessions_indexed_at) return;
    await dataManager.callAction(new ActionInfo('index-plan-sessions', Conversation.type, this.id, 'POST'));
  }

  /** Who `trustSenders` and `blockSenders` act on: every sender this conversation holds a message from. */
  async heldSenders(): Promise<IContactProfile[]> {
    if (!this.id) throw new Error('heldSenders requires this.id');
    const action = new ActionInfo('held-senders', Conversation.type, this.id, 'GET');
    return (await dataManager.callAction<null, IContactProfile[]>(action)) ?? [];
  }

  /** Trust every sender this conversation holds a message from (added to the contacts when new):
   *  what was held from them runs. */
  async trustSenders(): Promise<void> {
    if (!this.id) throw new Error('trustSenders requires this.id');
    await dataManager.callAction(new ActionInfo('trust-senders', Conversation.type, this.id, 'POST'));
  }

  /** Block every sender this conversation holds a message from (added to the contacts when new):
   *  the conversations only blocked contacts wrote in leave the stream inbox. */
  async blockSenders(): Promise<void> {
    if (!this.id) throw new Error('blockSenders requires this.id');
    await dataManager.callAction(new ActionInfo('block-senders', Conversation.type, this.id, 'POST'));
  }

  /** The web app THIS computer shows the conversation through (`setApp`), or null. One somebody shared into the
   *  conversation is not it. Mirrors Python `Conversation.app`. */
  get appTypeId(): TypeId | null {
    return (
      this.contextOfType(WebApp.type, 'private').find((t) => this.getContextEntryData(t, 'private')?.role === 'app') ??
      null
    );
  }

  /** Show this conversation through `app`, a web app whose page is a conversation app
   *  (`apps/conversation-app.ts`), on this computer only. Null shows it plainly. */
  async setApp(app: WebApp | TypeId | null): Promise<void> {
    if (!this.id) throw new Error('setApp requires this.id');
    const info = new ActionInfo('set-app', Conversation.type, this.id, 'POST');
    info.bodyParameters = { app: app && String(app instanceof TypeId ? app : app.typeId) };
    await dataManager.callAction(info);
  }

  /** The assets the people of this conversation give each other: what it needs, who asks, who gives. */
  get assets(): AssetExchange {
    if (!this.id) throw new Error('assets requires this.id');
    return new AssetExchange(this.id);
  }

  /** Run one of the channel's conversation verbs (`channel_spec.actions`). A refusal throws with
   *  the channel's own words. */
  async act(action: string, text = ''): Promise<{ ok: boolean; item_id?: string | null } | undefined> {
    if (!this.id) throw new Error('act requires this.id');
    const info = new ActionInfo('act', Conversation.type, this.id, 'POST');
    info.bodyParameters = { action, text };
    return dataManager.callAction<unknown, { ok: boolean; item_id?: string | null }>(info);
  }

  /** Change who the conversation is with, the way its channel does (`channel_spec.people`): on email an
   *  added person is copied from the next reply on. A refusal throws with the channel's own words. */
  async changePeople(change: {
    add?: { address: string; name?: string | null }[];
    remove?: string[];
  }): Promise<{ participants: IContactProfile[] } | undefined> {
    if (!this.id) throw new Error('changePeople requires this.id');
    const info = new ActionInfo('people', Conversation.type, this.id, 'POST');
    info.bodyParameters = change;
    return dataManager.callAction<unknown, { participants: IContactProfile[] }>(info);
  }

  /** Let the desk's assistant answer on this ticket, or not. The hub owns the switch; the row shown here takes its
   *  answer at once (the hub page has no copy that would bring it). */
  async setAssistant(enabled: boolean): Promise<void> {
    if (!this.id) throw new Error('setAssistant requires this.id');
    const info = new ActionInfo('assistant', Conversation.type, this.id, 'POST');
    info.hubReflect = true;
    info.bodyParameters = { enabled };
    const row = await dataManager.callAction<unknown, { assistant_enabled?: boolean | null }>(info);
    this.assistant_enabled = row?.assistant_enabled ?? enabled;
    dataManager.notifyEntityChanged(this);
  }

  /** Its people are whoever a message is addressed to (email): a reply goes to one and copies the rest. */
  get copiesPeople(): boolean {
    return this.isChannel && this.channel_spec?.people === 'recipients';
  }

  /** Who a reply sent now goes to, on a channel whose people are a message's recipients (email): the
   *  address it is written to and the ones it copies. `replyToId` is the message being answered, else the
   *  newest. `to` is empty where no reply can go out. */
  async replyPeople(replyToId?: string | null): Promise<{ to: string; cc: string[] }> {
    if (!this.id) throw new Error('replyPeople requires this.id');
    const info = new ActionInfo('reply_people', Conversation.type, this.id, 'POST');
    info.bodyParameters = { reply_to: replyToId };
    return dataManager.callAction<unknown, { to: string; cc: string[] }>(info);
  }

  /** When the newest message was sent — the time a list row shows and sorts by. The hub's row names
   *  it (`latest_message_at`); this computer's row keeps it as `updated_date`. Never the hub's
   *  `updated_date`, which any write to the conversation moves (a read receipt, a member change). */
  get recency(): string | Date | null {
    return this.latest_message_at ?? this.updated_date ?? null;
  }

  /** The stored field behind `recency` — what a list orders and pages by on the backend it reads. */
  static get recencyField(): 'latest_message_at' | 'updated_date' {
    return isHubOnly() ? 'latest_message_at' : 'updated_date';
  }

  /** The newest message: the log's latest pointer, or — for a row that keeps no log (the hub's) — the
   *  newest message the row names. A row's preview reads this; the log itself stays the log. */
  get latestMessagePointer(): ConversationMessagePointer | null {
    const logged = latestPointer(this.conversationMessageIds);
    if (logged || !this.latest_message_id) return logged;
    const at = this.latest_message_at;
    return {
      type: FlowMessage.type,
      id: this.latest_message_id,
      ts: at instanceof Date ? at.toISOString() : (at ?? ''),
    };
  }

  get conversationMessageIds(): ConversationMessagePointer[] {
    if (!this.message_ids) return [];
    let raw: RawConversationPointer[];
    try {
      raw = JSON.parse(this.message_ids) as RawConversationPointer[];
    } catch {
      return [];
    }
    const out: ConversationMessagePointer[] = [];
    for (const p of raw) {
      if (!p?.typeid || !p?.ts) continue;
      const dash = p.typeid.indexOf('-');
      if (dash <= 0) continue;
      out.push({ type: p.typeid.slice(0, dash), id: p.typeid.slice(dash + 1), ts: p.ts });
    }
    return out;
  }

  /**
   * Append a FlowMessage to this conversation. Hits the standard graph
   * action ``POST /api/v1/graph/conversation/<id>/add_message``; the local
   * backend forwards to the hub. Returns the persisted FlowMessage JSON.
   *
   * ``attachment``: optional list of Attachment-shaped entries. When at
   * least one entry requires a body bundle (FILE / PROMPT-with-file /
   * TYPE_ID) the hub stamps ``body_status=UPLOADING`` on the FM and the
   * caller is expected to fire ``fm.uploadBody()`` in the background.
   */
  async addMessage(
    text: string,
    opts: {
      sender_name?: string;
      attachment?: unknown[];
      shared_context_entities?: unknown[];
    } = {},
  ): Promise<IFlowMessage> {
    const action = new ActionInfo('add_message', this.typeId.type, this.typeId.id, 'POST');
    action.bodyParameters = {
      text,
      ...(opts.sender_name ? { sender_name: opts.sender_name } : {}),
      ...(opts.attachment && opts.attachment.length > 0 ? { attachment: opts.attachment } : {}),
      ...(opts.shared_context_entities && opts.shared_context_entities.length > 0
        ? { shared_context_entities: opts.shared_context_entities }
        : {}),
    };
    const res = await dataManager.callAction<unknown, IFlowMessage>(action);
    return res!;
  }

  /**
   * Rename a (shared) conversation. Issues the generic entity update
   * (``PUT /api/v1/graph/conversation/<id>`` with ``{title}``) and opts the call
   * into hub reflection, so for a ``remote`` conversation the local backend
   * forwards the rename to the hub, which fans the title update to the other
   * participants. Set ``overWs`` to send the update over the WebSocket
   * (``rest_api_msg``) instead of HTTP — both paths reflect identically.
   */
  async rename(title: string, opts: { overWs?: boolean } = {}): Promise<void> {
    const action = new ActionInfo('update', this.typeId.type, this.typeId.id, 'PUT');
    action.bodyParameters = { title };
    action.hubReflect = true;
    if (opts.overWs) {
      await dataManager.callActionOverWS<unknown, unknown>(action);
    } else {
      await dataManager.callAction<unknown, unknown>(action);
    }
    this.title = title;
  }

  /**
   * Set the conversation-scoped ``git_sharing_enabled`` default (asset shares
   * ride Git-origin metadata when true, copied bytes when false). Same transport
   * as {@link rename}: the generic entity update (``PUT /graph/conversation/<id>``
   * with ``{git_sharing_enabled}``) opted into hub reflection, so for a shared
   * (``remote``) conversation the local backend forwards it to the hub, which
   * persists the authoritative value; the peer's local mirror converges on its
   * next conversation-list sync (``_upsert_hub_conversation_metadata``). Any
   * participant may flip it — the latest submitted value wins.
   */
  async setGitSharingEnabled(enabled: boolean): Promise<void> {
    const action = new ActionInfo('update', this.typeId.type, this.typeId.id, 'PUT');
    action.bodyParameters = { git_sharing_enabled: enabled };
    action.hubReflect = true;
    await dataManager.callAction<unknown, unknown>(action);
    this.git_sharing_enabled = enabled;
  }

  /**
   * Fan out an "install in project" pick to the whole conversation: install
   * EVERY attachment of this conversation into ``projectId``. Backs binding a
   * conversation to a project so all its current assets (and, via the reception
   * path, future arrivals) become project assets. Receiver-local — no
   * hub-reflect. Returns the per-attachment outcome buckets.
   */
  /** The files across a conversation, newest first — one request (the `attachments` action);
   *  the StreamInbox row's paperclip lists these, and counts them as ``attachment_count``. */
  static async attachments(conversationId: string): Promise<ListedFile[]> {
    const action = new ActionInfo('attachments', 'conversation', conversationId, 'GET');
    return (await dataManager.callAction<null, ListedFile[]>(action)) ?? [];
  }

  async installAttachmentsIntoProject(
    projectId: string,
  ): Promise<{ installed: string[]; skipped: string[]; failed: string[] }> {
    const action = new ActionInfo('install-attachments', this.typeId.type, this.typeId.id, 'POST');
    action.bodyParameters = { project_id: projectId };
    const res = await dataManager.callAction<unknown, { installed: string[]; skipped: string[]; failed: string[] }>(
      action,
    );
    return {
      installed: res?.installed ?? [],
      skipped: res?.skipped ?? [],
      failed: res?.failed ?? [],
    };
  }

  /**
   * Reactive subscription to FlowMessage activity on this conversation.
   *
   * Wraps APIEntity's event emitter so callers can write
   *   ``conv.on(ConversationEvents.MESSAGE, m => ...)`` — every inbound
   *     ``data_op_msg(create)`` flow_message whose ``conversation_id``
   *     matches ``this.id``;
   *   ``conv.on(ConversationEvents.ACK, m => ...)`` — every ``update``
   *     frame that carries a delivery_status change (a receipt) for one
   *     of this conversation's messages.
   * The tap is installed lazily on the first MESSAGE/ACK subscription and
   * torn down when the last listener unregisters.
   *
   * Returns an unsubscribe function (compatible with the base ``on``).
   */
  override on(eventType: string | string[], callback: Callable): () => void {
    const types = Array.isArray(eventType) ? eventType : [eventType];
    // The tap feeds both MESSAGE (inbound creates) and ACK (receipt
    // updates), so install it for either subscription.
    const needsTap = types.includes(ConversationEvents.MESSAGE) || types.includes(ConversationEvents.ACK);
    if (needsTap) {
      this._ensureMessageTap();
    }
    const baseOff = super.on(eventType, callback);
    return () => {
      baseOff();
      if (needsTap) {
        this._maybeTearDownMessageTap();
      }
    };
  }

  private _msgTapOff: (() => void) | null = null;

  private _ensureMessageTap(): void {
    if (this._msgTapOff) return;
    const cm = ConnectionManager.getInstance();
    const handler = (typeIdStr: string, op: string, data: any, fromEntityStr?: string | null) => {
      // child_created addressed to THIS conversation: the envelope is inverted,
      // so the type check below would reject it (typeIdStr is the conversation,
      // not the message). A synced message arrives this way — the local
      // catch-up announces it as a child of its parent — so without this branch
      // `conv.on('message')` never fires for anything pulled in a sync.
      if (op === DataOp.CHILD_CREATED) {
        if (typeIdStr !== this.typeId.toString()) return;
        const childType = (fromEntityStr ?? '').split('-')[0];
        if (childType && childType !== FlowMessage.type) return;
        if (data) this.emit(ConversationEvents.MESSAGE, data as IFlowMessage);
        return;
      }
      const dash = typeIdStr.indexOf('-');
      if (dash <= 0) return;
      if (typeIdStr.slice(0, dash) !== FlowMessage.type) return;
      if (!data || data.conversation_id !== this.id) return;
      if (op === DataOp.CREATE) {
        this.emit(ConversationEvents.MESSAGE, data as IFlowMessage);
      } else if (op === DataOp.UPDATE && data.delivery_status != null) {
        // A receipt changed on one of this conversation's messages.
        this.emit(ConversationEvents.ACK, data as IFlowMessage);
      }
    };
    cm.on('on_data_op', handler);
    this._msgTapOff = () => cm.off('on_data_op', handler);
  }

  private _maybeTearDownMessageTap(): void {
    const listeners = (this as any)._eventListeners as Map<string, Callable[]>;
    // Keep the tap alive while either MESSAGE or ACK listeners remain.
    if (listeners.get(ConversationEvents.MESSAGE)?.length) return;
    if (listeners.get(ConversationEvents.ACK)?.length) return;
    this._msgTapOff?.();
    this._msgTapOff = null;
  }
}

export type CreateProjectConversationParams = {
  project_id: string;
  members: ConversationParticipant[];
  parent_conversation_id?: string;
  /** Optional display name. Backend falls back to a members summary when absent. */
  title?: string;
  /** Serialized TypeIds (e.g. ``"markdown-<uuid>"``) shared into this
   *  conversation. The backend DERIVES the owning project from the first one
   *  that has a project, falling back to ``project_id`` (the ambient default)
   *  when none resolves — so the project follows the shared entity, not the
   *  client's active project. */
  shared_context_entities?: string[];
};

export interface CreateProjectConversationResult {
  conversation_id: string;
  project_id: string;
  members: ConversationParticipant[];
  name?: string | null;
}

export async function createProjectConversation(
  params: CreateProjectConversationParams,
): Promise<CreateProjectConversationResult> {
  const action = new ActionInfo('conversation-create', null, null, 'POST');
  action.bodyParameters = params;
  const res = await dataManager.callAction<CreateProjectConversationParams, CreateProjectConversationResult>(action);
  return res!;
}

/** Start the agents this message is for again, after one could not start. The message says how it goes
 *  (`FlowMessage.handling_state`). */
export async function wakeAgents(conversationId: string, messageId: string): Promise<void> {
  const action = new ActionInfo('wake_agents', Conversation.type, conversationId, 'POST');
  action.hubReflect = true; // the hub starts an agent's machine; a desktop has no such action
  action.bodyParameters = { flow_message_id: messageId };
  await dataManager.callAction(action);
}

/** Staff-side: pick up (join) a helpdesk ticket so the caller receives its messages and can reply
 *  — the hub's ``conversation/<id>/pickup``; the desktop answers it too and lands the ticket. */
export async function pickupConversation(conversationId: string): Promise<{ conversation_id: string }> {
  const action = new ActionInfo('pickup', Conversation.type, conversationId, 'POST');
  // The hub's own action: an unpicked ticket has no row on this machine yet, and the desktop
  // has no `pickup` of its own (0c7e9d852) — answered locally it is a 404.
  action.hubReflect = true;
  action.bodyParameters = {};
  await dataManager.callAction(action);
  return { conversation_id: conversationId };
}

/** Staff-side: hand a picked ticket back to the desk queue — the hub's ``conversation/<id>/return``.
 *  The desktop answers it and keeps the ticket's row, refreshed from the hub. */
export async function releaseTicket(conversationId: string): Promise<{ conversation_id: string }> {
  const action = new ActionInfo('return', Conversation.type, conversationId, 'POST');
  action.bodyParameters = {};
  await dataManager.callAction(action);
  return { conversation_id: conversationId };
}

/** Close or reopen a helpdesk ticket — the hub's own ``conversation/<id>/close|reopen``
 *  (the hub owns the rule about who may settle). Its answer is the settled conversation; the
 *  local server folds it into the local row, which is what the requester's portal reads. */
export async function settleTicket(
  conversationId: string,
  verb: 'close' | 'reopen',
): Promise<{ conversation_id: string; status: ConversationStatus }> {
  const action = new ActionInfo(verb, Conversation.type, conversationId, 'POST');
  action.hubReflect = true;
  const row = await dataManager.callAction<undefined, { id: string; status: ConversationStatus }>(action);
  return { conversation_id: row?.id ?? conversationId, status: row!.status };
}

/** One row in the staff helpdesk triage queue (lightweight; not a full
 *  Conversation entity). Sourced from the hub via the helpdesk project. */
export interface HelpdeskTicket {
  conversation_id: string;
  title?: string | null;
  /** First-message text, truncated. */
  preview: string;
  /** Guest (ticket opener) hub user id. */
  initiated_by?: string | null;
  message_count: number;
  member_count: number;
  /** True when the calling staff user is already on the roster. */
  picked_up: boolean;
  /** Staff in the ticket. A picked ticket stays in the queue. */
  picked_up_by?: string[];
  /** Settlement state. The default queue is all-open; only an audit listing
   *  that asks for closed tickets sees anything else here. */
  status?: ConversationStatus;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ListHelpdeskTicketsResult {
  tickets: HelpdeskTicket[];
  project_id: string;
}

/** Staff triage queue: list the helpdesk project's tickets, including ones the
 *  caller hasn't picked up (which don't otherwise appear in their stream inbox).
 *  Members-only on the hub. */
/**
 * Tickets for a desk. Two callers, opposite questions:
 *
 * - a REQUESTER passes `projectId` — "which desk serves the project I'm in?"
 * - STAFF pass `deskProjectId` — "what is queued on MY desk?" — and it is used
 *   verbatim.
 *
 * Staff need the second form: a desk owner's own project has no desk of its
 * own, so resolving from it walks past their queue to whatever desk serves
 * *them*, and the hub rejects them as a guest on someone else's desk.
 */
export async function listHelpdeskTickets(
  projectId?: string | null,
  deskProjectId?: string | null,
): Promise<ListHelpdeskTicketsResult> {
  const action = new ActionInfo('helpdesk-tickets-list', null, null, 'POST');
  action.bodyParameters = {
    project_id: projectId ?? '',
    desk_project_id: deskProjectId ?? '',
  };
  const res = await dataManager.callAction<{ project_id: string; desk_project_id: string }, ListHelpdeskTicketsResult>(
    action,
  );
  return res ?? { tickets: [], project_id: '' };
}

export interface SyncFromHubResult {
  invitations: number;
  flow_messages: number;
}

export interface FetchConversationsResult {
  /** Freshly-merged list of local Conversations after hub upsert. */
  conversations: unknown[];
  /** Conversation ids that triggered a background message fetch (hub had
   *  more messages than local). The actual messages arrive via WS frames. */
  bg_fetch_dispatched: string[];
  /** False when the hub call(s) failed (network/config). The local list
   *  is still returned so the UI can render from cache. */
  hub_reachable: boolean;
  /** True when the hub returned 401 — UI should open the LoginDialog. */
  auth_required: boolean;
}

/** Unified hub catch-up: pulls the conversation + invitation lists in
 *  parallel, upserts hub metadata locally, and dispatches per-conversation
 *  background message fetches keyed off ``message_count`` deltas. Returns
 *  fast (the merged list); new messages arrive via WS ``data_op_msg``
 *  frames as the background fetchers complete. */
export async function fetchConversations(agentId?: string): Promise<FetchConversationsResult> {
  const action = new ActionInfo('conversation-list', null, null, 'POST');
  action.bodyParameters = agentId ? { agent_id: agentId } : {};
  const res = await dataManager.callAction<Record<string, never>, FetchConversationsResult>(action);
  return res ?? { conversations: [], bg_fetch_dispatched: [], hub_reachable: false, auth_required: false };
}

/** @deprecated Use {@link fetchConversations} instead. Kept as a one-release
 *  shim so existing UI call sites don't break in the same PR as the rename. */
export async function syncFromHub(): Promise<SyncFromHubResult> {
  const result = await fetchConversations();
  return {
    invitations: 0,
    flow_messages: result.bg_fetch_dispatched.length,
  };
}

export type AcceptInvitationParams = {
  invitation_id: string;
};

export interface AcceptInvitationResult {
  invitation_id: string;
  /** Id of the Conversation joined post-accept (direct-share invite flow). */
  conversation_id?: string | null;
  /** Id of the FlowMessage whose bundle was downloaded and unpacked, if any. */
  flow_message_id?: string | null;
  /** True when the targeted bundle download materialized the local Conversation. */
  bundle_unpacked: boolean;
}

export type DismissConversationParams = {
  conversation_id: string;
  agent_id?: string;
};

export interface DismissConversationResult {
  conversation_id: string;
  dismissed_at: string | null;
}

/** Strip-only dismiss: stamps ``dismissed_at = now()`` on the conversation so
 *  the Recent strip hides it. The row auto-revives when a FlowMessage newer
 *  than the stamp arrives. Stream Inbox ignores this field. */
export async function dismissConversation(params: DismissConversationParams): Promise<DismissConversationResult> {
  const action = new ActionInfo('conversation-dismiss', null, null, 'POST');
  action.bodyParameters = params;
  const res = await dataManager.callAction<DismissConversationParams, DismissConversationResult>(action);
  return res!;
}

export type ArchiveConversationParams = {
  conversation_id: string;
  agent_id?: string;
};

export interface ArchiveConversationResult {
  conversation_id: string;
  archived_at: string | null;
}

export interface ArchiveAllConversationsResult {
  archived: number;
  scanned: number;
  archived_at: string;
}

/** Conversation-level archive: stamps ``archived_at = now()``.
 *  Both Stream Inbox and Recent strip hide the row when set; auto-revives when a FlowMessage
 *  newer than the stamp arrives. Per-message ``FlowMessage.is_read`` is
 *  independent and not touched. */
export async function archiveConversation(params: ArchiveConversationParams): Promise<ArchiveConversationResult> {
  const action = new ActionInfo('conversation-archive', null, null, 'POST');
  action.bodyParameters = params;
  const res = await dataManager.callAction<ArchiveConversationParams, ArchiveConversationResult>(action);
  return res!;
}

/** Conversation-level unarchive: clears ``archived_at`` (back to null). The
 *  manual inverse of archive — the same effect the auto-revive achieves when a
 *  newer FlowMessage arrives. Local-only, like archive (the hub never sees
 *  ``archived_at``). */
export async function unarchiveConversation(params: ArchiveConversationParams): Promise<ArchiveConversationResult> {
  const action = new ActionInfo('conversation-unarchive', null, null, 'POST');
  action.bodyParameters = params;
  const res = await dataManager.callAction<ArchiveConversationParams, ArchiveConversationResult>(action);
  return res!;
}

/** Archive every conversation that isn't already archived. Skips already-
 *  archived rows server-side, so it stays cheap on repeat clicks. */
export async function archiveAllConversations(agentId?: string): Promise<ArchiveAllConversationsResult> {
  const action = new ActionInfo('conversation-archive-all', null, null, 'POST');
  action.bodyParameters = agentId ? { agent_id: agentId } : {};
  const res = await dataManager.callAction<Record<string, never>, ArchiveAllConversationsResult>(action);
  return res!;
}

export interface DeleteArchivedConversationsResult {
  /** Ids of conversations that succeeded both hub-side and locally. */
  deleted: string[];
  /** Per-item failure (e.g. hub returned 403 on a non-owner row). */
  failed: { id: string; reason: string }[];
  /** Total number of archived rows considered. */
  scanned: number;
}

/** Bulk delete-archived: best-effort loop on the server. For each archived
 *  row, the server classifies the user's role and either calls the hub
 *  delete/leave/decline action or just deletes locally. Per-item status is
 *  returned so the caller can surface partial failures. */
export async function deleteArchivedConversations(agentId?: string): Promise<DeleteArchivedConversationsResult> {
  const action = new ActionInfo('conversation-delete-archived', null, null, 'POST');
  action.bodyParameters = agentId ? { agent_id: agentId } : {};
  const res = await dataManager.callAction<Record<string, never>, DeleteArchivedConversationsResult>(action);
  return res!;
}

export type DeleteConversationMode = 'delete_for_all' | 'leave' | 'local';

export type DeleteConversationParams = {
  conversation_id: string;
  agent_id?: string;
  /** Caller picks the mode based on the user's relationship to the conv:
   *    - ``delete_for_all``: owner cascade-delete (rule 1)
   *    - ``leave``:          non-owner participant leaves (rule 3)
   *    - ``local``:          purely-local conv, no hub call (rule 2)
   */
  mode: DeleteConversationMode;
};

export interface DeleteConversationResult {
  id: string;
  mode: DeleteConversationMode;
}

/** Per-row conversation removal, through the hub's own conversation actions:
 *  ``leave`` → ``POST conversation/<id>/leave``; otherwise ``DELETE conversation/<id>/delete``
 *  (the owner's delete for everyone; on a desktop, a conversation that never reached the hub is
 *  deleted locally). The desktop answers both itself and drops its local copy. */
export async function deleteConversation(params: DeleteConversationParams): Promise<DeleteConversationResult> {
  const action =
    params.mode === 'leave'
      ? new ActionInfo('leave', 'conversation', params.conversation_id, 'POST')
      : new ActionInfo('delete', 'conversation', params.conversation_id, 'DELETE');
  const body: Record<string, string> = params.agent_id ? { agent_id: params.agent_id } : {};
  // "Remove here only" is said out loud: the desktop never widens it to a delete for everyone,
  // whatever its row's ``remote`` says. The owner's delete keeps the hub's own body.
  if (params.mode === 'local') body.mode = 'local';
  action.bodyParameters = body;
  await dataManager.callAction(action);
  return { id: params.conversation_id, mode: params.mode };
}

/** Thin alias: leave a shared conversation you don't own. */
export async function leaveConversation(params: {
  conversation_id: string;
  agent_id?: string;
}): Promise<DeleteConversationResult> {
  return deleteConversation({ conversation_id: params.conversation_id, mode: 'leave', agent_id: params.agent_id });
}

/** Accept a pending invitation on the hub and download just the unlocked bundle.
 *
 * Does NOT pull other accessible FlowMessages — that's the Refresh button's job
 * (``syncFromHub``). Keeps accept latency to ~one HTTP round-trip + one bundle
 * download.
 */
export async function acceptInvitation(params: AcceptInvitationParams): Promise<AcceptInvitationResult> {
  const action = new ActionInfo('invitation-accept', null, null, 'POST');
  action.bodyParameters = params;
  const res = await dataManager.callAction<AcceptInvitationParams, AcceptInvitationResult>(action);
  return res!;
}

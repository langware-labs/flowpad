import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import type { DecisionRun } from '../decision/types';
import type { InvitationState } from './invitation';
import { IEntity, EntityMerge } from '../IEntity';
import { ActionInfo } from '../models/ActionInfo';
import { ICloudOrigin, ICloudOriginLocal } from '../models/CloudOrigin';
import { IMessageEnvelope } from '../models/MessageEnvelope';
import { IMessageSender } from '../models/MessageSender';
import type { PageAccessRequest } from '../page-access';
import type { ItReplyMeta, ItRequestMeta } from './agent';
import type { ComputeCall } from './compute-op';
import { issueStatusOf, type IssueFix, type IssueSeverity, type IssueStatus } from './issue';
import { Callable } from '../types';
import { ConnectionManager, DataOp } from '../websocket';

/** How a calendar invite is answered. */
export type InviteAnswer = 'accepted' | 'declined' | 'tentative';

/** Where a guest message stands in screening. Mirrors the backend's `GuestMessageStatus`. */
export enum GuestMessageStatus {
  /** Waiting for the screening to answer; the text is not readable. */
  PENDING = 'pending',
  /** Screening passed, or a person released it: the message's text is readable. */
  PASSED = 'passed',
  /** Screening flagged it: the text stays hidden until a person releases or rejects it. */
  HELD = 'held',
  /** A person rejected it: the text stays hidden for good. */
  REJECTED = 'rejected',
}

/** Where one file of a guest message stands in screening. Mirrors the backend's `GuestFileStatus`. */
export enum GuestFileStatus {
  PENDING = 'pending',
  /** The filter read it and found nothing. */
  PASSED = 'passed',
  /** The filter read it and flagged it. */
  FLAGGED = 'flagged',
  /** Not sent to the filter (an image, or a type it cannot read): a person decides. */
  HELD = 'held',
}

/** One file of a guest message as the reference shows it once the message passed (a hub-made copy). */
export interface GuestFileMeta {
  name: string;
  media_type: string;
  size: number;
}

/** A guest message's reference in a ticket's team conversation (`metadata.guest_message`). */
export interface GuestMessageMeta {
  id: string;
  status: GuestMessageStatus;
  reasons?: string[];
  /** Who released or rejected it, once a person did. */
  decided_by?: string;
  /** Its files; named here only once the message passed (a name is attacker-written text). */
  files?: GuestFileMeta[];
  /** A reply for the customer the agent did not send because a person handles the ticket. */
  draft?: boolean;
}

/** What came of delivering a steer into the support agent's process. Mirrors the backend's `SteerStatus`. */
export enum SteerStatus {
  SENDING = 'sending',
  RAN = 'ran',
  /** The turn ran, but its reply was not sent: a person handles the ticket, so it came to the team as a draft. */
  HELD = 'held',
  FAILED = 'failed',
  BUSY = 'busy',
  CAPPED = 'capped',
}

/** A steer's delivery status in a ticket's team conversation (`metadata.steer`). */
export interface SteerMeta {
  agent: string;
  ticket: string;
  status: SteerStatus;
}

/** An act on a help-desk ticket (`metadata.ticket_event`); the message's `sender_id` is who did it. */
export interface TicketEventMeta {
  event: 'picked_up' | 'returned' | 'closed' | 'reopened' | 'solved' | 'viewed';
  by: string;
}

/** A Monitoring message's issue, as the hub stamps it (`metadata.issue`) and keeps it current. */
export interface IssueReplyMeta {
  issue_typeid: string;
  kind: string;
  severity: IssueSeverity;
  status: IssueStatus;
  count: number;
  title: string;
  detail: string;
  fix: IssueFix | null;
  subject_typeid: string;
  /** The technical failure behind `detail`, as the hub saw it. */
  cause: string;
  /** Whose machine it is about ("visitor 8f99"), or ''. */
  machine: string;
  /** When it last opened and when it ended (epoch seconds). */
  opened_at: number | null;
  resolved_at: number | null;
  /** The short "Resolved: …" / "Closed: …" line the hub posts after the issue's own message. */
  follow_up: boolean;
}

export enum DeliveryMode {
  EMAIL = 'email',
  REPO = 'repo',
}

export enum AttachmentType {
  TYPE_ID = 'type_id',
  FILE = 'file',
  REPO = 'repo',
  URL = 'url',
  PROMPT = 'prompt',
}

/** Lifecycle of a FlowMessage's body bundle on the hub. Mirrors
 *  flow_sdk.builtin.flow_message.BodyStatus exactly.
 *  - NA        : no body needed (text-only, or inline-only attachments).
 *  - UPLOADING : sender is staging the body; receivers must wait.
 *  - READY     : body is available at fs/download/<BODY_FILENAME>.
 *  - FAILED    : an upload attempt failed; the sender's outbox retries it (receivers wait).
 *  NA is terminal; UPLOADING / FAILED → READY. */
export enum BodyStatus {
  NA = 'na',
  UPLOADING = 'uploading',
  READY = 'ready',
  FAILED = 'failed',
}

/** Discriminator for special FlowMessage kinds. Mirrors
 *  flow_sdk.builtin.flow_message.FlowMessageKind exactly.
 *  - USER       : a normal message (the default for everything the user or
 *                 hub produces).
 *  - INVITATION : a local-only placeholder FlowMessage representing a pending
 *                 hub Invitation as the first row of a conversation; its
 *                 ``context_entities`` carry the backing Invitation TypeId so
 *                 the UI can read invitation_id off it for the Accept action.
 *  - SESSION_EVENT : a live-session lifecycle line ("Dana approved the live
 *                 session") rendered as a slim system line, not a bubble.
 *                 Doubles as the session-snapshot carrier via its
 *                 remote_worker_session TYPE_ID attachment. */
export enum FlowMessageKind {
  USER = 'user',
  INVITATION = 'invitation',
  SESSION_EVENT = 'session_event',
  /** Secured transfer: the quiet, automatic line of a key exchange in the share's thread (a slim line). */
  SEALED_NOTE = 'sealed_note',
  /** Ask for help: a person's request, sent like any message; its context rides as ordinary files. */
  HELP_REQUEST = 'help_request',
  /** A help request's diagnosis: its text is the bottom line, ``diagnosis.value.json`` the details. */
  DIAGNOSIS = 'diagnosis',
  /** What an automation answered: its text the headline, a ``<kind>.value.json`` the details. */
  AUTOMATION_RESULT = 'automation_result',
  /** A help-desk ticket was closed or reopened: the hub's line in the ticket, how the other side learns of it. */
  TICKET_EVENT = 'ticket_event',
  /** What the support agent writes to a ticket's team side: a reference the hub screens before its text is readable. */
  GUEST_MESSAGE = 'guest_message',
  /** The internal agent's message into the support agent's ticket process, with its delivery status. */
  STEER = 'steer',
}

/** The file a diagnosis message carries once shared -- re-derives the kind when the hub drops it. */
export const DIAGNOSIS_FILE = 'diagnosis.value.json';

/** What a help request's last line says while its diagnosis is still coming. The backend writes these words
 *  (``ask_for_help_action.py``: ``DIAGNOSIS_LINE`` + ``_ON_ITS_WAY``); ``test_diagnosis_line_parity.py`` keeps them equal. */
export const DIAGNOSIS_ON_ITS_WAY = 'on its way';
const DIAGNOSIS_PENDING = `Diagnosis: ${DIAGNOSIS_ON_ITS_WAY}`;

/** A help request's text once its diagnosis came as a message of its own: the line that still says it is on its
 *  way says what was found instead. Any other text is returned as it is. */
export function withDiagnosisFound(text: string, found: string | null | undefined): string {
  if (!found || !text.endsWith(DIAGNOSIS_PENDING)) return text;
  return text.slice(0, -DIAGNOSIS_ON_ITS_WAY.length) + found;
}

/** The file every help request carries -- what marks it as one on every machine (the hub drops ``kind``).
 *  Mirrors flow_sdk.builtin.flow_message.HELP_REQUEST_FILE. Plumbing: never shown as an attachment. */
export const HELP_REQUEST_FILE = 'help_request.value.json';
/** The value a message is drawn by, when it carries one: shown in place by its kind's viewer.
 *  Mirrors flow_sdk.builtin.flow_message.CARD_FILE. */
export const CARD_FILE = 'card.value.json';

/** The nano-app an app message carries: its block slot is drawn in place of the text.
 *  Mirrors flow_sdk.builtin.flow_message.APP_FILE. */
export const APP_FILE = 'app.html';

/** What an app message says before its app is opened (`MessageAppSpec`): a status word and its header line. */
export interface MessageApp {
  /** `AutomationResultStatus`: done | expired | cancelled | needs_review | failed. */
  status?: string | null;
  header: string;
}

/** Single source of truth for the body filename on the hub blob store.
 *  Must match flow_sdk.builtin.flow_message.BODY_FILENAME exactly — the
 *  parity unit test asserts this literal. */
export const BODY_FILENAME = 'body.flowmsg';

/** VFS subpath prefix for PROMPT-with-file attachments. Mirrors
 *  flow_sdk.builtin.flow_message.PROMPT_FILE_VFS_PREFIX. */
const PROMPT_FILE_VFS_PREFIX = 'prompt/';

/** Thrown by downloadBody() when called on an FM whose body_status != READY. */
export class BodyNotReadyError extends Error {
  constructor(status: BodyStatus | undefined) {
    super(`download_body refused: body_status=${status} (must be READY)`);
    this.name = 'BodyNotReadyError';
  }
}

/** One file a conversation lists — the backend's ``ListedFileSpec`` (``Conversation.attachments``). */
export interface ListedFile {
  message_id: string;
  ts: string | null;
  attachment: Attachment;
}

/** Read an Attachment's ``data`` field as a canonical string.
 *
 * The hub sometimes deserializes TYPE_ID attachments with ``data`` as a
 * parsed ``{type, id}`` TypeId object rather than the ``"<type>-<uuid>"``
 * string every UI consumer expects (chip rendering, ``.startsWith('prompt/')``,
 * ``.endsWith('.jsonl')``, ``.split('/')`` for filenames). Use this helper
 * at every read site so the shape variance is collapsed in one place.
 * Returns ``''`` when ``data`` is missing/unrecognized so consumers can use
 * length checks instead of typeof guards. */
export function attachmentDataString(a: Pick<Attachment, 'data'>): string {
  const d = a.data as unknown;
  if (typeof d === 'string') return d;
  if (d && typeof d === 'object' && !Array.isArray(d)) {
    const obj = d as { type?: string; id?: string };
    if (typeof obj.type === 'string' && typeof obj.id === 'string') {
      return `${obj.type}-${obj.id}`;
    }
  }
  return '';
}

/** The name of the file it carries: the last segment of its `data/<name>` subpath. */
export const attachmentFileName = (a: Pick<Attachment, 'data'>): string => attachmentDataString(a).split('/').pop() ?? '';

/** Entity id of a prompt it carries as an entity (`prompt-<id>`), or null for anything else. */
export function promptEntityIdOf(a: AttachmentReference): string | null {
  const data = attachmentDataString(a);
  return a.attachment_type === AttachmentType.TYPE_ID && data.startsWith('prompt-') ? data.slice('prompt-'.length) : null;
}

/** It carries a prompt, of either generation: inline text or a `prompt/<file>` path, or a library `prompt` entity.
 *  Mirrors the backend's `_is_prompt_attachment` (`notification_action.py`). */
export const isPromptAttachment = (a: AttachmentReference): boolean =>
  a.attachment_type === AttachmentType.PROMPT || promptEntityIdOf(a) !== null;

/** `value` as the `<kind>-<id>` TYPE_ID attachment a message carries it in — what `carriedValue` reads back, the
 *  mirror of `value_attachment` in `flow_message.py`. */
export const valueAttachment = (kind: string, id: string, value: object) => ({
  attachment_type: 'type_id' as const,
  data: `${kind}-${id}`,
  prompt_preview: JSON.stringify(value),
});

/** `{id, value}` from the first `<kind>-<id>` TYPE_ID attachment — a JSON object riding its
 *  `prompt_preview` (a value, not an entity), the mirror of `carried_value` in `flow_message.py`.
 *  A carrier whose preview is missing or not a JSON object reads as none. */
export function carriedValue<T extends object>(
  attachments: readonly Attachment[] | null | undefined,
  kind: string,
): { id: string; value: T } | null {
  const prefix = `${kind}-`;
  for (const a of attachments ?? []) {
    if (a?.attachment_type !== AttachmentType.TYPE_ID) continue;
    const data = attachmentDataString(a);
    if (!data.startsWith(prefix)) continue;
    try {
      const value: unknown = JSON.parse(a.prompt_preview ?? '');
      return value && typeof value === 'object' ? { id: data.slice(prefix.length), value: value as T } : null;
    } catch {
      return null;
    }
  }
  return null;
}

export interface Attachment {
  attachment_type: AttachmentType;
  /** TypeId string ("type-id"), relative file path, repo path, URL, or — for PROMPT — inline text or "prompt/<filename>" VFS subpath. */
  data: string;
  /** Absolute filesystem path — populated server-side for FILE / PROMPT-file attachments, null for others. */
  local_path?: string | null;
  /** Prompt-entity TYPE_ID attachments: inline copy of the prompt text so receivers
   *  can preview before the body bundle is downloaded. On a session carrier it holds
   *  the session marker JSON instead. NOTE: this field must also exist on the HUB's
   *  Attachment model — the hub silently drops unknown fields on the round-trip.
   *  Consent is a property of the session, never stamped per attachment. */
  prompt_preview?: string | null;
}

export type AttachmentReference = Pick<Attachment, 'attachment_type' | 'data'>;

/** What a message is. The hub drops `kind` from some rows; the file a help request or a diagnosis carries says it too. */
export function messageKind(fm: Pick<IFlowMessage, 'kind' | 'attachment'>): FlowMessageKind | null {
  const carries = (name: string) => (fm.attachment ?? []).some((a) => attachmentFileName(a) === name);
  if (fm.kind === FlowMessageKind.HELP_REQUEST || carries(HELP_REQUEST_FILE)) return FlowMessageKind.HELP_REQUEST;
  return carries(DIAGNOSIS_FILE) ? FlowMessageKind.DIAGNOSIS : (fm.kind ?? null);
}

/** A diagnosis: written by the machine, under the id of the person whose computer ran it. */
export const isDiagnosis = (fm: Pick<IFlowMessage, 'kind' | 'attachment'> | null | undefined): boolean =>
  !!fm && messageKind(fm) === FlowMessageKind.DIAGNOSIS;

/** What the newest diagnosis among `messages` found (its text), in whatever order they come. */
export function diagnosisFoundIn(
  messages: Iterable<Pick<IFlowMessage, 'kind' | 'attachment' | 'text' | 'created_date'>>,
): string | null {
  let found: string | null = null;
  let at = -Infinity;
  for (const fm of messages) {
    const text = fm.text?.trim();
    const written = fm.created_date ? new Date(fm.created_date).getTime() : 0;
    if (text && written >= at && isDiagnosis(fm)) [found, at] = [text, written];
  }
  return found;
}

/** The message a conversation's request for help is: the request, else the first diagnosis (one only received). */
export function helpRequestOf<M extends Pick<IFlowMessage, 'kind' | 'attachment'>>(messages: readonly M[]): M | null {
  const first = (kind: FlowMessageKind) => messages.find((m) => messageKind(m) === kind);
  return first(FlowMessageKind.HELP_REQUEST) ?? first(FlowMessageKind.DIAGNOSIS) ?? null;
}

/** Read the backend's missing-asset result; pending downloads are not warnings. */
export function isAttachmentMissing(
  fm: Pick<IFlowMessage, 'body_downloaded' | 'body_missing_attachments'>,
  attachment: AttachmentReference,
): boolean {
  const data = attachmentDataString(attachment);
  return (
    !!fm.body_downloaded &&
    (fm.body_missing_attachments ?? []).some(
      (missing) => missing.attachment_type === attachment.attachment_type && attachmentDataString(missing) === data,
    )
  );
}

/** Delivery receipt. Mirrors the hub-side schema. Monotonic transitions only:
 *  created → sent → delivered → received.
 *  - draft:     written here and not sent yet — a whole message only this machine holds
 *  - pending_send: composed while signed out; held locally until a login sends it (🕐 Pending)
 *  - created:   local only, hub has not accepted it (🕐 Pending)
 *  - sent:      accepted/stored on the hub (✓)
 *  - delivered: recipient's client pulled it (✓✓)
 *  - received:  recipient read it (✓✓ blue) */
export type DeliveryStatus = 'draft' | 'pending_send' | 'created' | 'sent' | 'delivered' | 'received';

/** How far the agent a message is for has come: its machine starts, it works, or its machine could not start. */
export type HandlingState = 'starting' | 'working' | 'failed';

/** What a draft remembers beyond the message itself: its composer's thread and its send choices. */
export interface MessageDraftOptions {
  thread_id?: string | null;
  call?: boolean;
  /** The prompt of that call, typed in its own box. Absent on a draft stored before the prompt
   *  had a box: there the draft's text is the prompt. */
  call_prompt?: string | null;
  task?: boolean;
  /** A private message: shown in the conversation to this machine's user only, until shared or dismissed. */
  private?: boolean;
}

/** Named event types emitted by ``Conversation`` and ``FlowMessage``. Use
 *  these instead of bare strings so call sites are typo-proof:
 *    conversation.on(ConversationEvents.MESSAGE, msg => ...)  // new inbound message
 *    conversation.on(ConversationEvents.ACK, msg => ...)      // a receipt changed
 *    message.on(ConversationEvents.ACK, () => ...)            // this message's receipt
 *    await message.waitForAck(timeoutMs)                      // resolve once received
 */
export enum ConversationEvents {
  /** A new inbound FlowMessage arrived on the conversation. */
  MESSAGE = 'message',
  /** A FlowMessage's delivery_status changed (delivered / received). */
  ACK = 'ack',
}

/** What an invite message carries (``flow_sdk/schema/data_spec/message_invite_spec.py``). */
export interface IMessageInvite {
  invitation_id: string;
  state: InvitationState;
  target_type: string;
  target_id: string;
  target_name?: string | null;
  roles?: string[];
  resolved_at?: string | null;
}

export interface MessageTagAssignment {
  source: 'manual' | 'classification' | 'automation';
  trigger_id?: string;
  run_id?: string;
  /** ISO time the tag was put on the message; absent on older assignments. */
  applied_at?: string;
}
export interface MessageAutomationEntry {
  id: string;
  trigger_id: string;
  automation_name: string;
  tag: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'skipped' | 'cancelled' | 'interrupted';
  run_id?: string;
  error?: string;
  /** ISO time the entry was queued; absent on older entries. */
  queued_at?: string;
}
export interface MessageProcessing {
  /** `blocked`: the sender is not trusted, so nothing runs on the message until the user lets it. */
  classification: 'pending' | 'running' | 'succeeded' | 'failed' | 'skipped' | 'blocked';
  classification_error?: string;
  assignments: Record<string, MessageTagAssignment>;
  queue: MessageAutomationEntry[];
  suppressed_tags: string[];
}
export interface MessageClassificationSettings {
  enabled: boolean;
  include_flow_tags: boolean;
  /** The tag tree messages are classified into. */
  root: string;
  /** The classifier's own automation: `enabled` is its switch. */
  trigger_id?: string | null;
}

/** Where a message lands (dry run): one full dot tag, or why there is none. */
export interface MessageClassification {
  exit_code: number;
  detail: string;
  /** The answer: `tag` is '' when the classifier read the message and no tag fits. */
  value?: { tag: string; confidence: number } | null;
  /** The decision API's closed reason when it could not be asked (`no_endpoint`, …). */
  unavailable?: string | null;
  /** The decision as it happened (`decision.run`): what was asked, every tag's probability, the wire. */
  run?: DecisionRun | null;
}

/** One conversation of a proposed classification (`stream_inbox.classification.conversation`). */
export interface ConversationTagging {
  conversation_id: string;
  message_id: string;
  title: string;
  before: string[];
  proposed: string[];
  action: 'keep' | 'apply' | 'change' | 'remove';
  reason: string;
  /** A new tag the conversation's agent asked for, and the main agent's answer. */
  asked?: { tag: string; meaning: string; answer: 'approved' | 'use_existing'; use?: string | null } | null;
  /** The decision model's own reading against the tree as the run would leave it; absent = not checked. */
  validation?: { detected: string; ok: boolean } | null;
}

/** One change to the tag tree (`stream_inbox.classification.tree_change`); `tag` is the name AFTER it. */
export interface TagTreeChange {
  op: 'added' | 'updated' | 'moved' | 'removed';
  tag: string;
  /** moved: the old name · updated: the old meaning. */
  was?: string | null;
  meaning?: string | null;
  color?: string | null;
  merged_into?: string | null;
  reason: string;
  asked_by?: number;
}

/** What a classification run proposes (`stream_inbox.classification`). It writes nothing; a person applies. */
export interface StreamInboxClassification {
  root: string;
  since?: string | null;
  until?: string | null;
  conversations: ConversationTagging[];
  tree_changes: TagTreeChange[];
}

/** A classification run: the durable call of the `stream-inbox-classifier` block. */
export type ClassificationRun = ComputeCall<StreamInboxClassification>;

export interface IFlowMessage extends IEntity {
  message_processing?: MessageProcessing | null;
  text?: string;
  instruction?: string | null;
  attachment?: Attachment[];
  sender_id?: string | null;
  sender_name?: string | null;
  /** The typed author, local only — read it through `senderOf`, which covers hub rows. */
  sender?: IMessageSender | null;
  receiver_address?: string | null;
  receiver_address_type?: string | null;
  /** User-given filename of the uploaded .flowmsg zip stored via fs/upload, e.g. "my-share.flowmsg". Null when no file was uploaded. */
  attachment_filename?: string | null;
  /** ID of the parent Conversation; null on legacy messages predating the field. */
  conversation_id?: string | null;
  is_read?: boolean;
  is_archived?: boolean;
  /** Receipt state — orthogonal to the local-only `is_read` flag. Set only
   *  by the hub via mark_delivered / mark_received actions; flows back to
   *  the sender as a data_op_msg(update) frame, subject to the parent
   *  reporting user's message-status sharing preference. */
  delivery_status?: DeliveryStatus;
  delivered_at?: string | null;
  received_at?: string | null;
  /** Set by the hub while the recipient agent works on an answer: the sender's "working…". */
  handling_at?: string | null;
  /** Hub-written, beside `handling_at`: how far that agent is. Absent = working, with nothing more to say. */
  handling_state?: HandlingState | null;
  /** The agent's name, as this conversation shows it. */
  handling_by?: string | null;
  /** What it is doing now: a transcript operation (`file_read`, `shell_command`, …) and, for a file, its name. */
  handling_doing?: string | null;
  handling_detail?: string | null;
  /** EVENT time — when the human sent this on its original channel. Written
   *  only by the backend stream inbox projection (from SourceItem.occurred_at);
   *  None for authored and hub-synced messages, whose event time is their
   *  own `created_date`. Read through `occurredAt`, never directly. */
  sent_at?: string | null;
  // NOTE: ``context`` (string[]) was renamed and consolidated into the
  // unified ``context_entities`` on IEntity. Read via
  // ``msg.contextEntities`` / ``msg.firstContextOfType('task')``.
  /** A draft's composer thread and send choices; null once sent. */
  draft_options?: MessageDraftOptions | null;
  /** Special-message discriminator. USER (default) is a normal message;
   *  INVITATION marks a local-only placeholder representing a pending hub
   *  Invitation as the first row of a conversation. The invitation TypeId
   *  lives in ``context_entities``. */
  kind?: FlowMessageKind;
  /** On an invite message (``kind=invitation``): the share it carries and what became of it. The hub
   *  updates ``state`` in place, so the card always reads the current answer. */
  invite?: IMessageInvite | null;
  /** This machine wrote it to send (the outbox's "mine"). Local only. */
  outbound?: boolean;
  /** Why the hub does not have it yet — set on a failed attempt, cleared when it lands. Local only. */
  delivery_failure?: import('./help-request').HubFailure | null;
  /** Body-bundle lifecycle on the hub. Defaults to NA when the message has
   *  no body. Stamped UPLOADING at hub add_message time when the incoming
   *  attachments require a packed body; sender flips to READY after upload.
   *  Receivers gate downloads on READY. */
  body_status?: BodyStatus;
  /** Why the body is FAILED, in user-readable words (set by the hub, e.g. when
   *  its stored copy was lost). Null otherwise. */
  body_error?: string | null;
  /** Live-session grouping key. Stamped at send time by the guest (who mints
   *  the session id) and on PromptCompletion replies by the host; receivers
   *  re-derive it from the `remote_worker_session-<id>` TYPE_ID attachment
   *  when the hub stripped the header field. */
  remote_worker_session_id?: string | null;
  /** Transient, server-derived. True when the bundle is unpacked, or all its
   *  assets are already local. A downloaded bundle can have missing assets. */
  body_downloaded?: boolean;
  /** Transient, server-derived references whose bytes are unavailable locally.
   *  With body_downloaded=true these are missing assets, not pending downloads. */
  body_missing_attachments?: AttachmentReference[];
  /** Transient, server-derived. True when the bundle's extracted tree persists
   *  under the message's staging dir — staged attachments are reviewable (and
   *  MessageAttachment rows exist) even though nothing is installed/indexed. */
  body_unpacked?: boolean;
  /** Forward provenance: id of the source FlowMessage this one was forwarded
   *  from (set only on forwarded clones — see forwardMessage). */
  cloned_from_id?: string | null;
  /** Original sender of the source message (for the "forwarded" chip). */
  cloned_from_sender_id?: string | null;
  /** Where the real record lives when this message CACHES a cloud one (a Gmail
   *  message, a Slack post). Null/absent means the message is ours — which is
   *  exactly the badge rule: no origin, no channel mark. */
  origin?: ICloudOrigin | null;
  origin_local?: ICloudOriginLocal | null;
  /** A machine's reply in an IT conversation: the hub's `metadata.it` (kept locally as `it_reply`). */
  it_reply?: ItReplyMeta | null;
  /** The owner's request in an IT conversation: its agent, operation and send (kept locally as `it_request`). */
  it_request?: ItRequestMeta | null;
  /** An Issue in a project's Monitoring conversation: the hub's `metadata.issue` (kept locally as `issue_reply`). */
  issue_reply?: IssueReplyMeta | null;
  /** A guest message's screening reference: the hub's `metadata.guest_message` (kept locally as `guest_message`). */
  guest_message?: GuestMessageMeta | null;
  /** A steer's delivery status: the hub's `metadata.steer` (kept locally as `steer`). */
  steer?: SteerMeta | null;
  /** An act on a help-desk ticket: the hub's `metadata.ticket_event` (kept locally as `ticket_event`). */
  ticket_event?: TicketEventMeta | null;
  /** An app message: its status and its app's header slot as text. Local only. */
  app?: MessageApp | null;
  /** A page on this computer that asked to use Flowpad (App access): its last request. Local only. */
  page_access?: PageAccessRequest | null;
  /** Hub-relayed opaque metadata (a hub-page read carries it raw). */
  metadata?: Record<string, unknown> | null;
  /** Sender, recipients, subject and event time of the cached record; projection-owned. */
  envelope?: IMessageEnvelope | null;
  /** The MessageThread this belongs to. Null = ungrouped, i.e. flat rendering
   *  (every message that predates threading). */
  thread_id?: string | null;
  /** Id of the message this replies to — the quote. On Flowpad's own chat it is the hub id, so it
   *  names the same message on every member's machine. */
  reply_to_id?: string | null;
  /** Flowpad's own chat: the message whose thread this one is in (the native thread's wire fact;
   *  the backend resolves it to `thread_id`). Null on channel messages. */
  thread_root_id?: string | null;
  /** The people tagged (`@name`): hub user ids. The hub keeps only members who may read the conversation. */
  mentions?: string[] | null;
  /** Set on a REFERENCE row: the SourceItem whose body this message renders.
   *  The stored row's `text` is always empty; reads arrive hydrated. */
  source_item_id?: string | null;
  /** Who reacted with what on a channel message — projection-owned. */
  reactions?: IMessageReaction[];
  /** Our answer to the calendar invite this message carries: accepted / declined / tentative, '' when none. */
  rsvp?: string;
  /** What the channel message did (approved, merged) — projection-owned; null when it only says something. */
  mark?: IMessageMark | null;
}

/** What a channel message did, drawn as a chip before its text — mirrors `MessageMarkSpec`
 *  (flow_sdk/sources/values/items.py). `key` is what an action's `done_mark` matches. */
export interface IMessageMark {
  key: string;
  label: string;
  tone?: 'positive' | 'negative' | 'neutral';
}

/** One person's emoji on a channel message — mirrors `MessageReaction`
 *  (flow_sdk/schema/data_spec/message_reaction_spec.py). `ours` marks the ones this machine put there. */
export interface IMessageReaction {
  emoji: string;
  by: string;
  by_name?: string | null;
  ours?: boolean;
  at?: string | null;
}

// `implements IFlowMessage` only checks the class; it contributes no members, so every
// field declared solely on IFlowMessage read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface FlowMessage extends EntityMerge<IFlowMessage> {}

/** The IT reply a hub message's `metadata.it` carries, else null. */
export function itReplyOf(metadata: Record<string, unknown> | null | undefined): ItReplyMeta | null {
  const it = metadata?.it;
  // Only a machine's reply names its node; the owner's IT message carries `metadata.it` too (its attachment names).
  return it && typeof it === 'object' && (it as ItReplyMeta).node_typeid ? (it as ItReplyMeta) : null;
}

/** The guest-message reference a team-conversation message's `metadata.guest_message` carries, else null. */
export function guestMessageOf(metadata: Record<string, unknown> | null | undefined): GuestMessageMeta | null {
  const ref = metadata?.guest_message as Partial<GuestMessageMeta> | undefined;
  return ref && typeof ref === 'object' && typeof ref.id === 'string' && ref.id ? (ref as GuestMessageMeta) : null;
}

/** The steer a team-conversation message's `metadata.steer` carries (it names its `ticket`), else null. */
export function steerOf(metadata: Record<string, unknown> | null | undefined): SteerMeta | null {
  const steer = metadata?.steer as Partial<SteerMeta> | undefined;
  return steer && typeof steer === 'object' && typeof steer.ticket === 'string' && steer.ticket
    ? (steer as SteerMeta)
    : null;
}

/** The act a ticket event's `metadata.ticket_event` names (a line from before `event` names only its `status`). */
export function ticketEventOf(metadata: Record<string, unknown> | null | undefined): TicketEventMeta | null {
  const raw = metadata?.ticket_event as { event?: unknown; status?: unknown; by?: unknown } | undefined;
  if (!raw || typeof raw !== 'object') return null;
  const event = raw.event ?? (raw.status === 'open' ? 'reopened' : raw.status);
  const known: TicketEventMeta['event'][] = ['picked_up', 'returned', 'closed', 'reopened', 'solved', 'viewed'];
  const act = known.find((k) => k === event);
  return act ? { event: act, by: typeof raw.by === 'string' ? raw.by : 'desk' } : null;
}

/** The Issue a Monitoring message's `metadata.issue` carries (it names `issue_typeid`), else null. */
export function issueReplyOf(metadata: Record<string, unknown> | null | undefined): IssueReplyMeta | null {
  const issue = metadata?.issue as Record<string, unknown> | undefined;
  if (!issue || typeof issue !== 'object' || typeof issue.issue_typeid !== 'string' || !issue.issue_typeid) return null;
  const fix = issue.fix as Partial<IssueFix> | null | undefined;
  return {
    issue_typeid: issue.issue_typeid,
    kind: typeof issue.kind === 'string' ? issue.kind : '',
    severity: issue.severity === 'warning' ? 'warning' : 'error',
    status: issueStatusOf(issue.status),
    count: typeof issue.count === 'number' ? issue.count : 1,
    title: typeof issue.title === 'string' ? issue.title : '',
    detail: typeof issue.detail === 'string' ? issue.detail : '',
    fix:
      fix && typeof fix.pointer === 'string' && fix.pointer ? { label: fix.label ?? '', pointer: fix.pointer } : null,
    subject_typeid: typeof issue.subject_typeid === 'string' ? issue.subject_typeid : '',
    cause: typeof issue.cause === 'string' ? issue.cause : '',
    machine: typeof issue.machine === 'string' ? issue.machine : '',
    opened_at: typeof issue.opened_at === 'number' ? issue.opened_at : null,
    resolved_at: typeof issue.resolved_at === 'number' ? issue.resolved_at : null,
    follow_up: issue.follow_up === true,
  };
}

/** The IT request a hub message's `metadata.it` names (the owner's message of a send), else null. */
export function itRequestOf(metadata: Record<string, unknown> | null | undefined): ItRequestMeta | null {
  const it = metadata?.it as Record<string, unknown> | undefined;
  if (!it || typeof it !== 'object' || it.node_typeid || typeof it.send_id !== 'string' || !it.send_id) return null;
  return {
    agent_id: typeof it.agent_id === 'string' ? it.agent_id : null,
    op_id: typeof it.op_id === 'string' ? it.op_id : null,
    send_id: it.send_id,
  };
}

const HANDLING_FIELDS = ['handling_at', 'handling_state', 'handling_by', 'handling_doing', 'handling_detail'] as const;

@registerEntity
export class FlowMessage extends APIEntity<FlowMessage> implements IFlowMessage {
  message_processing?: MessageProcessing | null;
  text?: string;
  instruction?: string | null;
  attachment?: Attachment[];
  sender_id?: string | null;
  sender_name?: string | null;
  sender?: IMessageSender | null;
  receiver_address?: string | null;
  receiver_address_type?: string | null;
  attachment_filename?: string | null;
  conversation_id?: string | null;
  is_read?: boolean;
  is_archived?: boolean;
  delivery_status?: DeliveryStatus;
  delivered_at?: string | null;
  received_at?: string | null;
  /** Set by the hub while the recipient agent works on an answer: the sender's "working…". */
  handling_at?: string | null;
  handling_state?: HandlingState | null;
  handling_by?: string | null;
  handling_doing?: string | null;
  handling_detail?: string | null;
  sent_at?: string | null;
  draft_options?: MessageDraftOptions | null;
  kind?: FlowMessageKind;
  invite?: IMessageInvite | null;
  body_status?: BodyStatus;
  body_error?: string | null;
  outbound?: boolean;
  delivery_failure?: import('./help-request').HubFailure | null;
  body_downloaded?: boolean;
  body_missing_attachments?: AttachmentReference[];
  body_unpacked?: boolean;
  cloned_from_id?: string | null;
  cloned_from_sender_id?: string | null;
  remote_worker_session_id?: string | null;
  origin?: ICloudOrigin | null;
  origin_local?: ICloudOriginLocal | null;
  it_reply?: ItReplyMeta | null;
  it_request?: ItRequestMeta | null;
  issue_reply?: IssueReplyMeta | null;
  guest_message?: GuestMessageMeta | null;
  steer?: SteerMeta | null;
  /** An act on a help-desk ticket: the hub's `metadata.ticket_event` (kept locally as `ticket_event`). */
  ticket_event?: TicketEventMeta | null;
  /** An app message: its status and its app's header slot as text. Local only. */
  app?: MessageApp | null;
  /** A page on this computer that asked to use Flowpad (App access): its last request. Local only. */
  page_access?: PageAccessRequest | null;
  /** Sender, recipients, subject and event time of the cached record; projection-owned. */
  envelope?: IMessageEnvelope | null;
  thread_id?: string | null;
  reply_to_id?: string | null;
  thread_root_id?: string | null;
  mentions?: string[] | null;
  source_item_id?: string | null;
  reactions?: IMessageReaction[];
  rsvp?: string;
  mark?: IMessageMark | null;
  static type: string = 'flow_message';

  static async classificationSettings(patch?: Partial<MessageClassificationSettings>): Promise<MessageClassificationSettings> {
    const action = new ActionInfo('classification-settings', FlowMessage.type, null, patch ? 'POST' : 'GET');
    if (patch) action.bodyParameters = patch;
    return (await dataManager.callAction<unknown, MessageClassificationSettings>(action))!;
  }

  /** Classify this message under the configured root. A dry run: nothing on the message changes. */
  async classify(): Promise<MessageClassification> {
    return FlowMessage.classifyById(this.id!);
  }

  /** `classify()` by id, for a caller that holds many ids and no entities (the classification table). */
  static async classifyById(id: string): Promise<MessageClassification> {
    const action = new ActionInfo('classify', FlowMessage.type, id, 'POST');
    action.bodyParameters = {};
    return (await dataManager.callAction<unknown, MessageClassification>(action))!;
  }

  /** Start a classification run on these conversations: one agent each. With none named, the backend takes
   *  the newest ones that wait for a tag. Durable — it outlives this page. */
  static async classifyConversations(conversations?: string[]): Promise<ClassificationRun> {
    const action = new ActionInfo('classify-conversations', FlowMessage.type, null, 'POST');
    action.bodyParameters = conversations ? { conversations } : {};
    return (await dataManager.callAction<unknown, ClassificationRun>(action))!;
  }

  /** Read a classification run again; this never starts work. */
  static async classificationRun(callId: string): Promise<ClassificationRun> {
    const action = new ActionInfo('classify-conversations', FlowMessage.type, null, 'GET');
    action.queryParameters = { call_id: callId };
    return (await dataManager.callAction<unknown, ClassificationRun>(action))!;
  }

  /** Make a proposal real: `conversations` (ids; absent = every row) and the tag tree changes — every one
   *  unless `tree` is false, or only those of the tags `tree` lists. A row brings the tree change its tag
   *  needs. No automation starts. */
  static async applyStreamInboxClassification(
    value: StreamInboxClassification,
    options: { conversations?: string[]; tree?: boolean | string[] } = {},
  ): Promise<{ applied: string[]; failed: Record<string, string>; tree: Record<string, 'applied' | 'already'> }> {
    const action = new ActionInfo('apply-stream-inbox-classification', FlowMessage.type, null, 'POST');
    action.bodyParameters = { value, ...options };
    return (await dataManager.callAction(action))!;
  }

  /** The state key an app message's nano-app is opened with: it names the message, so the app reads what it
   *  was opened on through the key. Only the app shell may ask; the same message answers the same key. */
  static async appKey(id: string): Promise<string> {
    const action = new ActionInfo('app-key', FlowMessage.type, id, 'POST');
    action.bodyParameters = {};
    return (await dataManager.callAction<unknown, { key: string }>(action))!.key;
  }

  /** For a nano-app: what its state key names (a message, or the `app.html` an agent showed) carries for it —
   *  `input` (a `{spec_kind, …}` value) and `saved` (what the app kept). Both null when the key names neither. */
  static async appData(): Promise<{ input: Record<string, unknown> | null; saved: unknown }> {
    return (await dataManager.callAction(new ActionInfo('app-data', FlowMessage.type, null, 'GET')))!;
  }

  /** For a nano-app: keep `saved` (plain JSON) on what its state key names. */
  static async saveAppData(saved: unknown): Promise<void> {
    const action = new ActionInfo('app-data', FlowMessage.type, null, 'POST');
    action.bodyParameters = { saved };
    await dataManager.callAction(action);
  }

  /** The ground truth so far: each labelled message's confirmed tag ('' = no tag fits) and its dataset. */
  static async classificationTruth(): Promise<{ dataset_id: string | null; tags: Record<string, string> }> {
    const action = new ActionInfo('classification-truth', FlowMessage.type, null, 'GET');
    return (await dataManager.callAction(action))!;
  }

  async setTags(tags: string[]): Promise<void> {
    await this.tagAction('set-tags', { tags });
  }

  /** Classify this message now — whatever the classifier's switch says, and again after a failure. */
  async classifyNow(): Promise<void> {
    await this.tagAction('classify-now', {});
  }

  /** Make `tag` this message's classification. Its automations do not start. */
  async applyClassification(tag: string): Promise<void> {
    await this.tagAction('apply-classification', { tag });
  }

  /** Run one automation on this message's tags that never ran (`trigger` is its rule's id). Once. */
  async runAutomation(trigger: string): Promise<void> {
    await this.tagAction('run-automation', { trigger });
  }

  /** Run one ended automation of this message's queue (done, failed or interrupted) again (`entry` is its id). */
  async rerunAutomation(entry: string): Promise<void> {
    await this.tagAction('rerun-automation', { entry });
  }

  /** Whether the message waits for the user's approval of its sender: not classified, no automation ran. */
  get automationBlocked(): boolean {
    return this.message_processing?.classification === 'blocked';
  }

  /** Let this held message run. Its sender stays untrusted. */
  async runOnce(): Promise<void> {
    await this.tagAction('run-once', {});
  }

  /** Trust whoever wrote this message (added to the contacts when new): everything held from them runs. */
  async runAlways(): Promise<void> {
    await this.tagAction('run-always', {});
  }

  private async tagAction(name: string, body: Record<string, unknown>): Promise<void> {
    const action = new ActionInfo(name, FlowMessage.type, this.id ?? null, 'POST');
    action.bodyParameters = body;
    const result = await dataManager.callAction<unknown, { tags: string[]; message_processing?: MessageProcessing | null }>(action);
    if (result) dataManager.deepAssign(this, result);
  }

  /** An unnamed message reads as a short quote of its text (chips, tabs); a given name wins. */
  getDisplayName(): string | null {
    if (this.name?.trim()) return null;
    const text = this.text?.trim().replace(/\s+/g, ' ');
    if (!text) return null;
    return `“${text.length > 32 ? `${text.slice(0, 32)}…` : text}”`;
  }

  constructor(entity: Partial<IFlowMessage> = {}) {
    super(entity);
    this.message_processing = entity.message_processing;
    this.text = entity.text;
    this.instruction = entity.instruction;
    this.attachment = entity.attachment;
    this.sender_id = entity.sender_id;
    this.sender_name = entity.sender_name;
    this.sender = entity.sender ?? null;
    this.receiver_address = entity.receiver_address;
    this.receiver_address_type = entity.receiver_address_type;
    this.attachment_filename = entity.attachment_filename;
    this.conversation_id = entity.conversation_id;
    this.is_read = entity.is_read ?? false;
    this.is_archived = entity.is_archived ?? false;
    this.delivery_status = entity.delivery_status ?? 'created';
    this.delivered_at = entity.delivered_at ?? null;
    this.received_at = entity.received_at ?? null;
    this.handling_at = entity.handling_at ?? null;
    this.handling_state = entity.handling_state ?? null;
    this.handling_by = entity.handling_by ?? null;
    this.handling_doing = entity.handling_doing ?? null;
    this.handling_detail = entity.handling_detail ?? null;
    this.sent_at = entity.sent_at ?? null;
    this.draft_options = entity.draft_options ?? null;
    this.kind = entity.kind ?? FlowMessageKind.USER;
    this.invite = entity.invite ?? null;
    this.body_status = entity.body_status ?? BodyStatus.NA;
    this.body_error = entity.body_error ?? null;
    this.outbound = entity.outbound ?? false;
    this.delivery_failure = entity.delivery_failure ?? null;
    this.body_downloaded = entity.body_downloaded ?? false;
    this.body_missing_attachments = entity.body_missing_attachments ?? [];
    this.body_unpacked = entity.body_unpacked ?? false;
    this.cloned_from_id = entity.cloned_from_id ?? null;
    this.cloned_from_sender_id = entity.cloned_from_sender_id ?? null;
    this.remote_worker_session_id = entity.remote_worker_session_id ?? null;
    this.origin = entity.origin ?? null;
    this.origin_local = entity.origin_local ?? null;
    this.it_reply = entity.it_reply ?? itReplyOf(entity.metadata);
    this.it_request = entity.it_request ?? itRequestOf(entity.metadata);
    // The hub rewrites `metadata.issue` as the issue moves; a raw hub read's metadata is the newest copy.
    this.issue_reply = issueReplyOf(entity.metadata) ?? entity.issue_reply ?? null;
    // Likewise the hub keeps `metadata.guest_message` / `metadata.steer` current as screening and delivery end.
    this.guest_message = guestMessageOf(entity.metadata) ?? entity.guest_message ?? null;
    this.steer = steerOf(entity.metadata) ?? entity.steer ?? null;
    this.ticket_event = entity.ticket_event ?? ticketEventOf(entity.metadata);
    this.app = entity.app ?? null;
    this.page_access = entity.page_access ?? null;
    this.envelope = entity.envelope ?? null;
    this.thread_id = entity.thread_id ?? null;
    this.reply_to_id = entity.reply_to_id ?? null;
    this.thread_root_id = entity.thread_root_id ?? null;
    this.mentions = entity.mentions ?? [];
    this.source_item_id = entity.source_item_id ?? null;
    this.reactions = entity.reactions ?? [];
    this.rsvp = entity.rsvp ?? '';
    this.mark = entity.mark ?? null;
  }

  /** A whole message that arrives without the mark says it was taken off: a row's empty fields are not sent. */
  protected onEntityUpdate(data: Partial<IFlowMessage>): void {
    if (!('sender_id' in data || 'delivery_status' in data)) return;
    for (const field of HANDLING_FIELDS) if (!(field in data)) data[field] = null;
  }

  /** Answer the calendar invite this channel message carries. A channel's refusal throws, saying why. */
  async answerInvite(answer: InviteAnswer): Promise<void> {
    if (!this.id) throw new Error('answerInvite requires this.id');
    const action = new ActionInfo('answer_invite', FlowMessage.type, this.id, 'POST');
    action.bodyParameters = { answer };
    await dataManager.callAction<unknown, unknown>(action);
    this.rsvp = answer;
  }

  /**
   * Put our `emoji` on this channel message (or, with `remove`, take it back — all of ours when
   * `emoji` is empty). Answers the message's reactions after. A channel that cannot show the emoji
   * refuses; the error says which.
   */
  async react(emoji: string, remove = false): Promise<IMessageReaction[]> {
    if (!this.id) throw new Error('react requires this.id');
    const action = new ActionInfo('react', FlowMessage.type, this.id, 'POST');
    action.bodyParameters = { emoji, remove };
    const data = await dataManager.callAction<unknown, { reactions?: IMessageReaction[] }>(action);
    this.reactions = data?.reactions ?? [];
    return this.reactions;
  }

  /** Written here and not sent yet — the first state of `delivery_status`. */
  get is_draft(): boolean {
    return this.delivery_status === 'draft';
  }

  /** A private message: a draft the conversation shows to this machine's user only. */
  get is_private(): boolean {
    return this.is_draft && !!this.draft_options?.private;
  }

  /** Send this draft: the same message, through the send every message takes. `replyToId` names
   *  what it answers now and `threadRootId` the native thread it is written in; `call` says whether its
   *  prompt goes with it as a prompt call (default: as it was drafted). */
  async sendDraft(
    opts: { replyToId?: string | null; threadRootId?: string | null; call?: boolean; mentions?: string[] } = {},
  ): Promise<{ id: string; flow_message_id: string; conversation_id: string; message_count: number }> {
    const action = new ActionInfo('send-draft', 'flow_message', this.id ?? null, 'POST');
    action.bodyParameters = {
      ...(opts.replyToId ? { reply_to_id: opts.replyToId } : {}),
      ...(opts.threadRootId ? { thread_root_id: opts.threadRootId } : {}),
      ...(opts.mentions?.length ? { mentions: opts.mentions } : {}),
      ...(opts.call === undefined ? {} : { call: opts.call }),
    };
    const res = await dataManager.callAction<
      unknown,
      { id: string; flow_message_id: string; conversation_id: string; message_count: number }
    >(action);
    return res!;
  }

  /** Delete this message everywhere. Allowed only for the sender of the
   *  message or the conversation owner — the backend (and hub) enforce that
   *  gate. On a shared conversation this fans a DELETE out to every
   *  participant; the message's entire existence (DB row + on-disk record
   *  folder) is erased. POSTs /api/v1/graph/flow_message/<id>/remove-message. */
  async remove(): Promise<void> {
    if (!this.id) throw new Error('remove requires this.id');
    await this.post<unknown>('remove-message');
  }

  // -------- Header / Body interface (principle #6) -------- //

  /** WHEN THIS MESSAGE ENTERED THE CONVERSATION — mirrors
   *  FlowMessage.occurred_at on the backend. Its position in the feed and the
   *  time on its bubble. Deliberately excludes `updated_date`: a message's
   *  place is fixed when it is sent, and a delivery receipt (which bumps the
   *  hub's `updated_date` and syncs back under LWW) must not slide it past
   *  replies already written. Render THIS, never created_date/updated_date. */
  get occurredAt(): string | null {
    const pick = this.sent_at ?? this.created_date ?? null;
    // Base-entity clocks are string|Date on the wire type; normalize to ISO.
    return pick instanceof Date ? pick.toISOString() : pick;
  }

  /** True iff at least one attachment requires a packed body bundle.
   *  Mirrors flow_sdk.builtin.flow_message.FlowMessage.has_body exactly. */
  hasBody(): boolean {
    for (const att of this.attachment ?? []) {
      if (att.attachment_type === AttachmentType.FILE) return true;
      if (att.attachment_type === AttachmentType.TYPE_ID) return true;
      if (att.attachment_type === AttachmentType.PROMPT && (att.data ?? '').startsWith(PROMPT_FILE_VFS_PREFIX)) {
        return true;
      }
    }
    return false;
  }

  /** Return the underlying attachment list (not a copy). */
  attachments(): Attachment[] {
    return this.attachment ?? [];
  }

  /** Pack + upload this message's body via the local backend, which handles
   *  the hub fs/upload and the body_status state transitions.
   *  POSTs /api/v1/graph/flow_message/<id>/upload_body. */
  async uploadBody(
    _opts: { onProgress?: (pct: number) => void; transferMode?: 'copy' | 'git' | 'both' } = {},
  ): Promise<this> {
    if (!this.id) throw new Error('uploadBody requires this.id');
    await this.post<unknown>('upload_body', { transfer_mode: _opts.transferMode ?? 'copy' });
    this.body_status = BodyStatus.READY;
    this.attachment_filename = BODY_FILENAME;
    return this;
  }

  /** Download + unpack this message's body via the local backend.
   *  Throws BodyNotReadyError when body_status != READY.
   *  POSTs /api/v1/graph/flow_message/<id>/download_body. */
  async downloadBody(_opts: { onProgress?: (pct: number) => void; overwrite?: boolean } = {}): Promise<this> {
    if (this.body_status !== BodyStatus.READY) {
      throw new BodyNotReadyError(this.body_status);
    }
    if (!this.id) throw new Error('downloadBody requires this.id');
    const action = new ActionInfo('download_body', FlowMessage.type, this.id, 'POST');
    // On a genuine collision the backend replies 409 {asset_conflict:true}; the
    // caller can re-invoke with overwrite:true to replace the on-disk asset.
    action.bodyParameters = { overwrite: _opts.overwrite ?? false };
    await dataManager.callAction<unknown, unknown>(action);
    return this;
  }

  /**
   * The single UI entrypoint for pulling this message's attachment bytes onto
   * local disk — every download surface (chips, context panel, prompt build)
   * goes through here rather than building an ``fs/download`` URL by hand.
   *
   * This is frontend gate #1: when there is no downloadable body
   * (``body_status`` NA = none was ever uploaded, UPLOADING = not landed yet)
   * it is a NO-OP — we never fire a request that the backend would have to 404.
   * Only a READY body delegates to ``downloadBody()`` (which posts the
   * ``download_body`` action and unpacks; ``attachment[].local_path`` then
   * materialises and an entity UPDATE re-renders the chips as downloaded).
   */
  async downloadAttachments(opts: { onProgress?: (pct: number) => void } = {}): Promise<this> {
    if (this.body_status !== BodyStatus.READY) return this;
    return this.downloadBody(opts);
  }

  // -------- Realtime receipt (ack) subscription -------- //

  private _ackTapOff: (() => void) | null = null;

  /**
   * Subscribe to receipt changes on THIS message.
   *
   * ``message.on(ConversationEvents.ACK, m => ...)`` fires every time the
   * hub fans a delivery_status update (delivered → received) back for this
   * message id; the callback receives the updated ``IFlowMessage``. Any
   * other event type falls through to the base emitter unchanged.
   */
  override on(eventType: string | string[], callback: Callable): () => void {
    const types = Array.isArray(eventType) ? eventType : [eventType];
    if (types.includes(ConversationEvents.ACK)) {
      this._ensureAckTap();
    }
    const baseOff = super.on(eventType, callback);
    return () => {
      baseOff();
      if (types.includes(ConversationEvents.ACK)) {
        this._maybeTearDownAckTap();
      }
    };
  }

  /**
   * Resolve once this message reaches delivery_status='received' (the
   * receiver has read it), or reject after ``timeoutMs``. Resolves
   * immediately when the message is already received — replaces the manual
   * "poll getById().delivery_status" loop.
   */
  waitForAck(timeoutMs = 15_000): Promise<this> {
    if (this.delivery_status === 'received') return Promise.resolve(this);
    return new Promise<this>((resolve, reject) => {
      let off: (() => void) | null = null;
      const timer = setTimeout(() => {
        off?.();
        reject(new Error(`waitForAck timed out after ${timeoutMs}ms (message ${this.id})`));
      }, timeoutMs);
      off = this.on(ConversationEvents.ACK, (m: IFlowMessage) => {
        if (m.delivery_status !== 'received') return;
        // Mirror the receipt onto this entity so callers can read it
        // straight away regardless of data_op listener ordering.
        this.delivery_status = m.delivery_status;
        this.received_at = m.received_at ?? this.received_at;
        this.delivered_at = m.delivered_at ?? this.delivered_at;
        clearTimeout(timer);
        off?.();
        resolve(this);
      });
    });
  }

  /** Install a low-level data_op tap that emits ``ACK`` for update frames
   *  carrying a delivery_status change on this message id. Idempotent. */
  private _ensureAckTap(): void {
    if (this._ackTapOff) return;
    const cm = ConnectionManager.getInstance();
    const handler = (typeIdStr: string, op: string, data: any) => {
      if (op !== DataOp.UPDATE) return;
      const dash = typeIdStr.indexOf('-');
      if (dash <= 0) return;
      if (typeIdStr.slice(0, dash) !== FlowMessage.type) return;
      if (typeIdStr.slice(dash + 1) !== this.id) return;
      if (!data || data.delivery_status == null) return;
      this.emit(ConversationEvents.ACK, data as IFlowMessage);
    };
    cm.on('on_data_op', handler);
    this._ackTapOff = () => cm.off('on_data_op', handler);
  }

  /** Tear the tap down once the last ACK listener unsubscribes. */
  private _maybeTearDownAckTap(): void {
    if (this._eventListeners.get(ConversationEvents.ACK)?.length) return;
    this._ackTapOff?.();
    this._ackTapOff = null;
  }
}

export interface UploadedAttachment {
  /** The MessageAttachment row staged for review. */
  id: string;
  asset_type: string;
  asset_id: string;
  name: string | null;
}

export interface UploadFlowMessageResult {
  message_id: string;
  task_id: string | null;
  conversation_id: string | null;
  was_new_task: boolean;
  /** What the file staged — reviewable and installable before anything goes live. */
  attachments: UploadedAttachment[];
}

export interface UploadConflict {
  type: string;
  id: string;
}

export async function uploadFlowMessage(
  file: File,
  options: { overwrite?: boolean } = {},
): Promise<UploadFlowMessageResult> {
  const formData = new FormData();
  formData.append('file', file);

  const action = new ActionInfo('flow-message-upload', null, null, 'POST');
  if (options.overwrite) action.queryParameters = { overwrite: 'true' };
  action.bodyParameters = formData;
  const res = await dataManager.callAction<FormData, UploadFlowMessageResult>(action);
  return res!;
}

export interface ExportFlowMessageParams {
  /** The message the recipient reads. */
  text: string;
  /** TypeIds of every entity the file carries (`skill-<uuid>`, …). */
  asset_references: string[];
  /** Pack files git excludes too — set only after the sender saw them (`checkShareAttachments`). */
  include_gitignored?: boolean;
}

/** Pack entities into one `.flowmsg` with no conversation — an offline package
 *  handed to someone as a file. Returns the zip bytes. */
export async function exportFlowMessage(params: ExportFlowMessageParams): Promise<Blob> {
  const action = new ActionInfo('flow-message-export', null, null, 'POST', true, false, null, 'blob');
  action.bodyParameters = { ...params };
  return (await dataManager.callAction<ExportFlowMessageParams, Blob>(action))!;
}

export interface InstallAttachmentsResult {
  installed: string[];
  skipped: string[];
  failed: string[];
  /** Why each failed row failed, keyed by MessageAttachment id. */
  errors: Record<string, string>;
}

/** Install every attachment of one message into a project — the review
 *  dialog's "Install all" for a message that has no conversation. */
export async function installMessageAttachments(
  flowMessageId: string,
  projectId: string,
): Promise<InstallAttachmentsResult> {
  const action = new ActionInfo('install-attachments', FlowMessage.type, flowMessageId, 'POST');
  action.bodyParameters = { project_id: projectId };
  return (await dataManager.callAction<{ project_id: string }, InstallAttachmentsResult>(action))!;
}

/** URL for downloading a local FlowMessage as a `.flowmsg` bundle. */
export function localFlowMessageBundleUrl(flowMessageId: string): string {
  return new ActionInfo('create-and-download-local-flowmsg', FlowMessage.type, flowMessageId, 'GET').fullActionUrl;
}

/** URL for streaming one file from a FlowMessage's embedded VFS storage. */
export function flowMessageAttachmentDownloadUrl(flowMessageId: string, vfsPath: string): string {
  const action = new ActionInfo('fs', FlowMessage.type, flowMessageId, 'GET');
  action.subpath = `download/${vfsPath}`;
  return action.fullActionUrl;
}

export interface MarkResult {
  updated?: string[];
  skipped?: Array<{ id: string; reason: string; current?: string }>;
}

export interface ForwardMessageResult {
  conversation_id: string;
  message_count?: number;
  flow_message_id: string;
  cloned_from_id?: string | null;
}

/**
 * Forward an existing message into another conversation. The backend clones
 * it (new id, the caller as sender, fresh timestamps, `cloned_from_id`
 * provenance, copied attachment bytes) and dispatches the clone through the
 * same pipeline as a fresh send — hub header + body upload included.
 * POSTs /api/v1/graph/flow_message/<id>/forward.
 */
export async function forwardMessage(flowMessageId: string, conversationId: string): Promise<ForwardMessageResult> {
  const action = new ActionInfo('forward', FlowMessage.type, flowMessageId, 'POST');
  action.bodyParameters = { conversation_id: conversationId };
  const res = await dataManager.callAction<{ conversation_id: string }, ForwardMessageResult>(action);
  return res!;
}

/**
 * Batch read-ack: tells the local server (which forwards to the hub) that
 * the listed FlowMessages have been seen by the current user. Hub flips
 * their `delivery_status` to "received" and fans an UPDATE frame back to
 * the sender when the reporting user shares message status.
 */
export async function markFlowMessagesReceived(flow_message_ids: string[]): Promise<MarkResult | null> {
  if (flow_message_ids.length === 0) return null;
  const action = new ActionInfo('mark_received', 'flow_message', null, 'POST');
  action.bodyParameters = { flow_message_ids };
  return dataManager.callAction<{ flow_message_ids: string[] }, MarkResult>(action);
}

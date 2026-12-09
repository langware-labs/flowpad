import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';

export interface SendReplyExtras {
  /** Inline prompt text to attach as a PROMPT attachment. */
  promptText?: string;
  /** A one-shot prompt for the receiver to approve and run once: rides the message as a
   *  `process_call-<id>` value (never a Prompt entity); the receiver answers with a status. */
  callPrompt?: string;
  /** Files to attach as PROMPT attachments (each stored under prompt/<filename>). */
  promptFiles?: File[];
  /** TypeId strings (e.g. "skill-<uuid>") to attach as TYPE_ID attachments. */
  assetReferences?: string[];
  /** Additional TypeId strings to publish in the FlowMessage's *shared*
   *  context (deduped against the conversation TypeIds already stamped by
   *  the backend). The wire field is ``shared_context_entities``. */
  sharedContextEntities?: string[];
  /** Transfer policy + per-share opt-ins for body-bundle attachments. */
  shareConfig?: {
    transferMode?: 'copy' | 'git' | 'both';
    /** Mint a FAVORITE bookmark on the receiver at install. Default off. */
    createBookmark?: boolean;
    /** The sender saw which files git excludes and chose to send them. Without it a copy-mode send
     *  that would carry such files is refused once (`share_has_gitignored`). */
    includeGitignored?: boolean;
  };
  /** Live-session grouping key. The backend stamps it on the FlowMessage and
   *  auto-appends the authoritative `remote_worker_session-<id>` TYPE_ID
   *  carrier attachment (the hub drops unknown header fields). */
  remoteWorkerSessionId?: string;
  /** What the host runs the prompt text as: a prompt (absent), a `command` or a `control` script.
   *  Only a kind the session's host approved is accepted. */
  turnKind?: string;
  /** Session settings, honored only on the prompt that OPENS a session
   *  (a prompt send without `remoteWorkerSessionId`). */
  replyPolicy?: 'auto' | 'review';
  /** The message this send answers: it quotes it and joins the thread rooted at it
   *  (the backend derives the thread root). Must be a message of the same conversation. */
  replyToId?: string | null;
  /** Write into the thread of this message (an open thread's root) without quoting anyone.
   *  Ignored when `replyToId` is set — the answered message decides the thread then. */
  threadRootId?: string | null;
  /** Hub user ids of the people tagged with `@name` in the text; the hub keeps those who may read the
   *  conversation and tells them (an email, and a notification on their Flowpad). */
  mentions?: string[];
  /** Typed values the message carries (`<kind>-<id>` with its value in `prompt_preview`), e.g. a
   *  form's answers. Checked by `add_message` on the desktop and the hub alike. */
  attachment?: ValueAttachment[];
}

/** A typed value riding a message: what `value_attachment` builds on the Python side. */
export interface ValueAttachment {
  attachment_type: 'type_id';
  data: string;
  prompt_preview: string;
}

/** Serialize shareConfig to the backend's snake_case share_config shape.
 *  Kept in one place so the multipart and JSON send paths agree. */
function serializeShareConfig(cfg: SendReplyExtras['shareConfig']): Record<string, unknown> {
  return {
    transfer_mode: cfg?.transferMode ?? 'copy',
    ...(cfg?.createBookmark ? { create_bookmark: true } : {}),
    ...(cfg?.includeGitignored ? { include_gitignored: true } : {}),
  };
}

export interface SendReplyTarget {
  /** Conversation to append to. */
  conversationId: string;
}

/** What a send answers with: the new message's row id (a draft send answers too). */
export interface SentReply {
  id: string | null;
}

export async function sendReply(
  target: SendReplyTarget,
  message: string,
  files?: File[],
  extras?: SendReplyExtras,
): Promise<SentReply> {
  const conversationId = target?.conversationId ?? null;
  if (!conversationId) {
    throw new Error('sendReply requires a conversationId');
  }

  // Single send endpoint: conversation/<id>/add_message. The conversation id
  // rides in the URL — the local backend (handle_add_message) reads it there.
  const action = new ActionInfo('add_message', 'conversation', conversationId, 'POST');
  const hasAssetRefs = !!(extras?.assetReferences && extras.assetReferences.length > 0);
  const hasFiles =
    (files && files.length > 0) ||
    (extras?.promptFiles && extras.promptFiles.length > 0) ||
    hasAssetRefs;
  const sharedCtxEntities = (extras?.sharedContextEntities ?? []).filter(Boolean);
  if (hasFiles) {
    const form = new FormData();
    form.append('text', message);
    if (extras?.promptText) form.append('prompt_text', extras.promptText);
    if (extras?.callPrompt) form.append('call_prompt', extras.callPrompt);
    for (const file of files ?? []) {
      form.append('files', file, file.name);
    }
    for (const file of extras?.promptFiles ?? []) {
      form.append('prompt_files', file, file.name);
    }
    if (hasAssetRefs) {
      form.append('asset_references', JSON.stringify(extras!.assetReferences));
    }
    if (extras?.shareConfig) {
      form.append('share_config', JSON.stringify(serializeShareConfig(extras.shareConfig)));
    }
    for (const ce of sharedCtxEntities) {
      form.append('shared_context_entities', ce);
    }
    if (extras?.remoteWorkerSessionId) {
      form.append('remote_worker_session_id', extras.remoteWorkerSessionId);
      if (extras.turnKind) form.append('turn_kind', extras.turnKind);
    }
    if (extras?.replyPolicy) form.append('reply_policy', extras.replyPolicy);
    if (extras?.replyToId) form.append('reply_to_id', extras.replyToId);
    if (extras?.threadRootId) form.append('thread_root_id', extras.threadRootId);
    if (extras?.mentions?.length) form.append('mentions', JSON.stringify(extras.mentions));
    if (extras?.attachment?.length) form.append('attachment', JSON.stringify(extras.attachment));
    action.bodyParameters = form;
    // File sends are multipart — binary bodies only travel over REST.
    return sentReply(await dataManager.callAction(action));
  } else {
    // A FlowMessage body, the hub's `add_message` shape; the local server reads the same `text`
    // (handle_add_message) and takes the desktop's extra fields, which only desktop controls set.
    const body: Record<string, unknown> = { type: 'flow_message', text: message };
    if (extras?.promptText) body.prompt_text = extras.promptText;
    if (extras?.callPrompt) body.call_prompt = extras.callPrompt;
    if (sharedCtxEntities.length > 0) body.shared_context_entities = sharedCtxEntities;
    if (extras?.shareConfig) body.share_config = serializeShareConfig(extras.shareConfig);
    if (extras?.remoteWorkerSessionId) body.remote_worker_session_id = extras.remoteWorkerSessionId;
    if (extras?.remoteWorkerSessionId && extras.turnKind) body.turn_kind = extras.turnKind;
    if (extras?.replyPolicy) body.reply_policy = extras.replyPolicy;
    if (extras?.replyToId) body.reply_to_id = extras.replyToId;
    if (extras?.threadRootId) body.thread_root_id = extras.threadRootId;
    if (extras?.mentions?.length) body.mentions = extras.mentions;
    if (extras?.attachment?.length) body.attachment = extras.attachment;
    action.bodyParameters = body;
    // REST, not the socket: only the local server answers REST frames over its WebSocket.
    return sentReply(await dataManager.callAction(action));
  }
}

function sentReply(data: unknown): SentReply {
  const id = (data as { id?: unknown } | null | undefined)?.id;
  return { id: typeof id === 'string' && id ? id : null };
}

export async function refreshNotifications(projectPath?: string): Promise<void> {
  const action = new ActionInfo('refresh', 'notification', null, 'POST');
  action.bodyParameters = { project_path: projectPath ?? '' };
  await dataManager.callAction(action);
}


/**
 * Reply into the cloud channel a conversation came from (Gmail, later Slack).
 *
 * A separate endpoint from `sendReply`, not a flag on it: that path carries
 * hub semantics — cloud-login gates, remote-send forks, body uploads, delivery
 * receipts — none of which apply to an email.
 *
 * Resolves once DISPATCHED, not once delivered. An agent turn takes tens of
 * seconds; the reply appears in the conversation by the ordinary ingest route
 * when the worker records it.
 */
export interface ChannelSendExtras {
  /** The message this reply quotes (a FlowMessage id); on a thread-only channel it answers in its thread. */
  replyToId?: string | null;
  /** Files to send — the channel refuses what it cannot take, with the reason. */
  files?: File[];
}

export async function sendToChannel(
  conversationId: string,
  text: string,
  agentId?: string,
  extras: ChannelSendExtras = {},
): Promise<void> {
  if (!conversationId) {
    throw new Error('sendToChannel requires a conversationId');
  }
  const action = new ActionInfo('send_external', 'conversation', conversationId, 'POST');
  const files = extras.files ?? [];
  if (files.length > 0) {
    // Multipart: binary bodies only travel over REST.
    const form = new FormData();
    form.append('text', text);
    if (agentId) form.append('agent_id', agentId);
    if (extras.replyToId) form.append('reply_to_id', extras.replyToId);
    for (const file of files) form.append('files', file, file.name);
    action.bodyParameters = form;
  } else {
    action.bodyParameters = {
      text,
      ...(agentId ? { agent_id: agentId } : {}),
      ...(extras.replyToId ? { reply_to_id: extras.replyToId } : {}),
    };
  }
  await dataManager.callAction(action);
}

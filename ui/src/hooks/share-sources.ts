/**
 * ShareSource — entity-specific share PREP, factored out of the per-entity
 * dialogs (EntityShareDialog / SendPlanNotificationDialog).
 *
 * A ShareSource knows how to turn "the thing being shared" into a send payload
 * (asset references + shared context + files). Every entity rides as an
 * existing TYPE_ID attachment — a ShareSource NEVER mints a new entity, and it
 * does NOT create a Conversation (conversation selection/creation is owned by
 * the share screen via `useSendToConversation`). This is what kills the
 * duplicate-conversation bug: prep runs once, the Conversation is chosen
 * (existing) or created (once) separately.
 *
 * `prepare()` is resolve-once: its result is cached, so a click → error → retry
 * reuses the same payload instead of re-resolving.
 */
import {
  ActionInfo,
  AgenticProcess,
  Artifact,
  dataManager,
  fsManager,
  TypeId,
  type ConversationSendPayload,
} from '@sdk';

export interface SharePrepPayload {
  /** Serialized TypeIds → TYPE_ID attachments on the FlowMessage. */
  assetReferences: string[];
  /** Serialized TypeIds → shared context on both the FM and (backend-side) the
   *  conversation it lands in. */
  sharedContextEntities: string[];
  /** Optional files (e.g. a session transcript) to ride the body bundle. */
  files?: File[];
  /** Body transfer policy for this share. Defaults to copy. */
  shareConfig?: ConversationSendPayload['shareConfig'];
}

export interface SharePrepOptions {
  recipientEmails: string[];
  senderName?: string | null;
  /** Local user id — stamped as Task.shared_by_id so SharedTaskView renders. */
  senderId?: string | null;
  /** Conversation/Task title resolved by the dialog (typed for `requiresTitle`
   *  sources, else `defaultTitle` or the auto-title). */
  title?: string;
  projectId?: string | null;
  /** Process sources only: attach the session transcript. Default true. */
  attachTranscript?: boolean;
  /** Extra user-picked files to include. */
  files?: File[];
}

export interface ShareSource {
  /** Chip text in the dialog header. */
  label: string;
  /** Canonical entity whose project owns this share (never the active project). */
  ownerRef?: TypeId;
  /** Exact entity references that can be removed without preparing the source. */
  previewAssets?: { ref: TypeId; label: string }[];
  /** Short type badge (e.g. "SESSION", "PLAN"). */
  typeLabel?: string;
  /** Default new-conversation / Task title when the source supplies one. */
  defaultTitle?: string;
  /** Prompt for a title input (ask-help, which has no underlying entity). */
  requiresTitle?: boolean;
  /** Show the file-attach UI. */
  supportsFiles?: boolean;
  /** Offer the transcript-attach toggle (AgenticProcess only). */
  isProcess?: boolean;
  /** Static body transfer policy for this source. */
  shareConfig?: ConversationSendPayload['shareConfig'];
  /** Offer the "Create bookmark" checkbox — the shared thing is a navigable
   *  entity the receiver could favorite (assets/artifacts, not raw files or
   *  message forwards). */
  bookmarkable?: boolean;
  /** The asset TypeId to preflight for Git-sharing eligibility. Presence gates
   *  the Share dialog's Git toggle (only asset/artifact sources set it — never
   *  sessions, forwards, collaboration invites, or raw files). The backend
   *  ``git_share_preflight`` action resolves whether this asset lives in a clean,
   *  pushed Git worktree with a usable origin; the toggle enables only when it
   *  does, and packing revalidates (never silently falls back to copy). */
  gitPreflightRef?: TypeId;
  /** The entity whose MEMBERSHIP the recipients must be granted for this share
   *  to mean anything. A Project is the case: the conversation is only the
   *  delivery channel, and without a project role edge the hub never pushes the
   *  row, so the recipient gets a message and no project to install. The dialog
   *  grants this BEFORE sending, through the entity's own `share(recipients)` —
   *  the same call the team Share panel makes — so the recipient receives a
   *  project invitation whose accept materializes and clones it. */
  accessGrantRef?: TypeId;
  /** Sharing a thing (an asset, artifact, file or folder): a new conversation
   *  titled "<Name> has shared <thing>", and an invite link at the end. It shares
   *  that thing only — nobody is added to the project it lives in. (An agent in a project is not shared this way:
   *  `ShareAgentDialog` shares its project.) */
  shareAsThing?: boolean;
  /** The entity whose type may need a step before the share (``pre_share`` action: a credential
   *  needs its project's secret manager). The dialog asks the backend first and shows that step
   *  when it answers ``needed``; nothing here knows a type. */
  preShareRef?: TypeId;
  prepare(opts: SharePrepOptions): Promise<SharePrepPayload>;
}

/** Wrap a factory's prep fn with resolve-once caching. */
function resolveOnce(
  fn: (opts: SharePrepOptions) => Promise<SharePrepPayload>,
): (opts: SharePrepOptions) => Promise<SharePrepPayload> {
  let cached: SharePrepPayload | null = null;
  return async (opts) => {
    if (cached) return cached;
    cached = await fn(opts);
    return cached;
  };
}

/**
 * Plain entity/doc (markdown, chart, …): rides as a TYPE_ID attachment +
 * shared context. No fork, no Task.
 */
export function genericEntityShareSource(
  typeId: TypeId,
  opts: { label?: string; typeLabel?: string } = {},
): ShareSource {
  const ref = typeId.toString();
  return {
    label: opts.label ?? ref,
    typeLabel: opts.typeLabel ?? typeId.type,
    defaultTitle: opts.label,
    bookmarkable: true,
    shareAsThing: true,
    ownerRef: typeId,
    previewAssets: [{ ref: typeId, label: opts.label ?? ref }],
    // File-backed assets may be shared by their Git origin — the dialog's Git
    // toggle preflights this ref; eligibility is decided backend-side.
    gitPreflightRef: typeId,
    preShareRef: typeId,
    prepare: resolveOnce(() =>
      Promise.resolve({
        assetReferences: [ref],
        sharedContextEntities: [ref],
      }),
    ),
  };
}

/**
 * Project share. Two things have to happen and only one of them is a message:
 * the recipient needs a ROLE on the project (that is what makes the hub push
 * the row to them), and the thread carries the note that it happened.
 *
 * Unlike an asset, a project is NOT carried as a TYPE_ID attachment: the bundle
 * has no family that can pack one (`_pack_attachment_entry` has no project
 * case), so an asset reference would ride as a permanently-missing attachment
 * and render as a chip that resolves to nothing. It travels as shared context,
 * and the files travel by Git origin as they always have.
 */
export function projectShareSource(typeId: TypeId, opts: { label?: string } = {}): ShareSource {
  const ref = typeId.toString();
  return {
    label: opts.label ?? ref,
    typeLabel: typeId.type,
    defaultTitle: opts.label,
    bookmarkable: true,
    gitPreflightRef: typeId,
    accessGrantRef: typeId,
    prepare: resolveOnce(() =>
      Promise.resolve({
        assetReferences: [],
        sharedContextEntities: [ref],
      }),
    ),
  };
}

/**
 * Dependency-folder share. A folder ALWAYS travels as a Git origin the receiver
 * clones — never as copied bytes — so Git here is the POLICY, not a per-share
 * option: `shareConfig.transferMode` is pinned and `gitPreflightRef` is
 * deliberately omitted, which is what keeps the dialog's Git toggle from
 * rendering (`gitCapable` reads that ref) and keeps the conversation's
 * `git_sharing_enabled` preference out of it — mandatory isn't a preference.
 *
 * Eligibility is NOT skipped: the gate in front of the dialog preflights this
 * folder and remediates (set up git / commit + push) before the dialog ever
 * opens, and packing revalidates and fails closed.
 */
export function folderShareSource(folderTypeId: TypeId, opts: { label: string }): ShareSource {
  const ref = folderTypeId.toString();
  return {
    label: opts.label,
    typeLabel: 'FOLDER',
    defaultTitle: opts.label,
    bookmarkable: true,
    shareAsThing: true,
    shareConfig: { transferMode: 'git' },
    prepare: resolveOnce(() =>
      Promise.resolve({
        assetReferences: [ref],
        sharedContextEntities: [ref],
      }),
    ),
  };
}

/**
 * Artifact share. When the sender opts into Git mode (the dialog's Git toggle),
 * a Git-backed artifact rides as a metadata declaration plus GitOrigin and the
 * receiver resolves the checkout from git on Download; otherwise it copies.
 * Git mode is opt-in per conversation — never auto-forced from the artifact's
 * origin — so artifacts and generic assets share one path.
 */
export function artifactShareSource(
  artifact: Artifact,
  opts: { label?: string; typeLabel?: string } = {},
): ShareSource {
  const ref = artifact.typeId.toString();
  return {
    label: opts.label ?? artifact.displayName ?? ref,
    typeLabel: opts.typeLabel ?? artifact.kind ?? Artifact.type,
    defaultTitle: opts.label ?? artifact.displayName,
    bookmarkable: true,
    shareAsThing: true,
    ownerRef: artifact.typeId,
    previewAssets: [{ ref: artifact.typeId, label: opts.label ?? artifact.displayName ?? ref }],
    // Eligibility (clean + pushed worktree with a usable origin) is resolved by
    // the backend preflight against this ref, not the artifact's cached origin.
    gitPreflightRef: artifact.typeId,
    prepare: resolveOnce(() =>
      Promise.resolve({
        assetReferences: [ref],
        sharedContextEntities: [ref],
      }),
    ),
  };
}

/**
 * AgenticProcess session: share the session's transcript entity (any worker:
 * ``claude_session``, ``codex_session``, ``copilot_session``). The transcript
 * rides as the TYPE_ID attachment (the message chip) and the shared context
 * carries transcript + process, so the backend's mutual context linking
 * connects process ↔ message. Optionally attaches files. No fork, no Task —
 * the transcript is the shared artifact.
 */
export function agenticProcessShareSource(
  typeId: TypeId,
  opts: { label?: string; defaultTitle?: string } = {},
): ShareSource {
  return {
    label: opts.label ?? `Session ${typeId.id.slice(0, 8)}`,
    typeLabel: 'SESSION',
    defaultTitle: opts.defaultTitle ?? opts.label,
    supportsFiles: true,
    isProcess: true,
    prepare: resolveOnce((o) => prepareProcessTranscript(typeId, o)),
  };
}

/** The transcript entity a share attaches for a process (any worker), as the backend's
 *  ``session-transcript`` action names it; undefined when it has none. Never throws. */
export async function loadSessionTranscript(typeId: TypeId): Promise<string | undefined> {
  const action = new ActionInfo('session-transcript', AgenticProcess.type, typeId.id, 'POST');
  const result = await dataManager
    .callAction<Record<string, never>, { type_id: string | null }>(action)
    .catch(() => null);
  return result?.type_id ?? undefined;
}

/** Share prep for an AgenticProcess (session): the session's transcript is
 *  the chip and rides the shared context alongside the process, so the
 *  backend's mutual context linking connects the two. */
async function prepareProcessTranscript(typeId: TypeId, o: SharePrepOptions): Promise<SharePrepPayload> {
  const transcriptRef = o.attachTranscript === false ? undefined : await loadSessionTranscript(typeId);

  const processRef = `${AgenticProcess.type}-${typeId.id}`;
  return {
    // The chip: the transcript when a session exists, else the process.
    assetReferences: [transcriptRef ?? processRef],
    sharedContextEntities: transcriptRef ? [transcriptRef, processRef] : [processRef],
    files: o.files?.length ? o.files : undefined,
  };
}

/**
 * Collaborate on the current vibe workspace: like {@link agenticProcessShareSource}
 * (attaches the session transcript, offers the transcript checkbox) but framed as
 * a collaboration — the user names what they want to collaborate on (`requiresTitle`).
 * When no session process is active yet (`typeId` is null), falls back to a
 * title-only invite with nothing attached, so the modal still works.
 */
export function collaborateShareSource(typeId: TypeId | null, opts: { label?: string } = {}): ShareSource {
  return {
    label: opts.label ?? 'Collaborate',
    typeLabel: 'COLLABORATE',
    requiresTitle: true,
    // A process gives us a transcript to attach (+ the checkbox); without one
    // the invite is title-only.
    ...(typeId ? { supportsFiles: true, isProcess: true } : {}),
    prepare: resolveOnce((o) =>
      typeId
        ? prepareProcessTranscript(typeId, o)
        : Promise.resolve({ assetReferences: [], sharedContextEntities: [] }),
    ),
  };
}

/**
 * Raw file on a compute node (file browser / interactive-tab side menu): the
 * bytes ride as a FILE attachment in the body bundle — the same mechanism as
 * pasted screenshots. No entity is minted; the receiver gets the file itself.
 */
export function fileShareSource(args: { computeNodeTypeId: TypeId; absPath: string }): ShareSource {
  const fileName = args.absPath.split('/').pop() || args.absPath;
  return {
    label: fileName,
    typeLabel: 'FILE',
    defaultTitle: fileName,
    supportsFiles: true,
    prepare: resolveOnce(async (o) => {
      const blob = await fsManager.download(args.computeNodeTypeId, args.absPath, {
        asBlob: true,
      });
      const file = new File([blob as Blob], fileName);
      return {
        assetReferences: [],
        sharedContextEntities: [],
        files: [file, ...(o.files ?? [])],
      };
    }),
  };
}

/**
 * A source that attaches nothing — the meaning rides elsewhere (the backend
 * `forward` action for a message clone). It only labels the share;
 * recipients/conversation are chosen in the dialog.
 */
function noAssetShareSource(label: string, typeLabel: string): ShareSource {
  return {
    label,
    typeLabel,
    defaultTitle: label,
    prepare: resolveOnce(() => Promise.resolve({ assetReferences: [], sharedContextEntities: [] })),
  };
}

/**
 * Forward-a-message: the backend's `forward` action owns the packaging (it
 * clones the source FlowMessage, attachments and all). The dialog's `commit`
 * override does the POST; this source just labels the share.
 *
 * A new conversation started by the forward is titled after the one the message
 * came from — `FW: <its title>`, never stacked — or after the message when that
 * conversation has no title.
 */
export function messageForwardShareSource(args: { label: string; conversationTitle?: string | null }): ShareSource {
  const source = noAssetShareSource(args.label, 'MESSAGE');
  const from = args.conversationTitle?.trim();
  if (!from) return source;
  return { ...source, defaultTitle: /^fwd?:/i.test(from) ? from : `FW: ${from}` };
}

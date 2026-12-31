import { InviteCard, inviteFromMessage } from '@src/components/conversation/InviteCard';
import { inviteOf } from '@src/components/calendar-view/event-invite';
import { CalendarInviteCard } from '@src/components/conversation/CalendarInviteCard';
import { EventInviteCard } from '@src/components/conversation/EventInviteCard';
import { resolveProcessDisplayName } from '@src/components/terminal/process-display-name';
import { automationLineage, automationState } from '@src/hooks/conversation/useMessageAutomationSessions';
import { openableValue } from './ConversationAutomationChip';
import { DockPointer } from '@src/navigation/DockPointer';
import { MessageLifecycle, type Lifecycle } from './message-lifecycle';
import type { TaskPeople } from './task-it';
import { t } from '@lingui/core/macro';
import { isViewer } from './conversation-category';
import {
  Agent,
  Artifact,
  createConversationForShare,
  dataContext,
  dataManager,
  FlowMessage,
  gitOriginCloneUrl,
  fsStore,
  isImagePath,
  launchWizard,
  MessageAttachment,
  Project,
  Prompt,
  Task,
  Trigger,
  TypeId,
  User,
  type AgenticProcess,
  type GitOrigin,
  type WorkerStatus,
  type AnyEntity,
  isRemoteControlAssistant,
  FlowpadDiagnosis,
  textBeforeDiagnosis,
  personOf,
  type AddressKind,
} from '@sdk';
import { canOpenContact, FLOWPAD, type PersonLookup } from '@src/components/contacts/person';
import { FromFile } from '@src/components/contacts/FromFile';
import { PersonCard } from '@src/components/contacts/ContactName';
import { isValidIdentifier } from '@sdk/models/TypeId';
import { profileLabel, type IUserProfile } from '@sdk/models/MessageEnvelope';
import { SenderKind, senderOf, ticketSenderId } from '@sdk/models/MessageSender';
import { useEntity } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { AutomationNote } from '@src/components/automations/AutomationPrefix';
import { useStagedMessageReview } from '@src/components/conversation/StagedMessageReview';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { type ITask, TaskKind } from '@sdk/entities/task';
import type { ConversationMessage, ConversationParticipant } from '@sdk/entities/conversation';
import {
  AttachmentType,
  BodyStatus,
  attachmentFileName,
  FlowMessageKind,
  APP_FILE,
  CARD_FILE,
  DIAGNOSIS_FILE,
  messageKind,
  HELP_REQUEST_FILE,
  forwardMessage,
  isAttachmentMissing,
} from '@sdk/entities/flow-message';
import { Braces, Download, File, Forward, Loader2, Play, X } from 'lucide-react';
import { useValueKind } from '@src/components/value-viewer/useValueKind';
import { MessageBubble } from './MessageBubble';
import { MessageRunStatus } from './MessageRunStatus';
import { RequestDiagnosisStatus } from './RequestDiagnosisStatus';
import { ActionButtons } from '@src/components/action-buttons/ActionButtons';
import type { AppAction } from '@sdk/apps/conversation-app';
import { AttachmentChip, AttachmentChipState } from './AttachmentChip';
import { MessageAttachmentsChip } from './MessageAttachmentsChip';
import { isLightboxMedia } from '@src/components/ui/media-lightbox';
import { AssetEditor, LOCAL_COMPUTE_NODE, editorForPath } from '@src/navigation/asset-doc-types';
import { basename } from '@src/components/asset-manager/asset-row-helpers';
import { ContextEntityChip, EntityChip, iconForEntity } from './EntityChip';
import { GitRepoChip } from './GitRepoChip';
import { CredentialValueLock } from './CredentialValueLock';
import { useIsAdvanced } from '@src/contexts/view-mode-context';
import { chipStateFor } from './useMessageAttachments';
import { useLocalProject } from './asset-review/ProjectInstallAction';
import { AssetReviewDialog } from './asset-review/AssetReviewDialog';
import { MessageValueCard } from './MessageValueCard';
import { MessageWidget } from './MessageWidget';
import type { MessageMenuExtra } from './MessageActionsMenu';
import { byContextOrder, contextFile, useFileLook } from './context-files';
import { namesOfMentioned } from './mentions';
import { TESTABLE_TYPES } from './asset-review/test-prompt';
import { RunSkillOnHomeMachine, useRunSkillWithProjectPrompt } from './asset-review/useRunReceivedSkill';
import { useLocalUser } from './useLocalUser';
import { localBundleUrl } from './flow-message-drafts';
import { MessageComposer } from './MessageComposer';
import {
  diagnosisSenderName,
  fileSenderName,
  participantLabelByUserId,
  personName,
  unresolvedSenderLabel,
  warnUnresolvedSender,
} from './participant-display';
import { useAttachments, type AttachmentTypeChipView } from './useAttachments';
import { AttachmentDownloadWarning } from './AttachmentDownloadWarning';
import { dockPointerForLocalFile } from './attachment-url';
import { ShareToConversationDialog } from '@src/components/share-to-conversation/ShareToConversationDialog';
import { messageForwardShareSource } from '@src/hooks/share-sources';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import type { SendTarget } from '@src/hooks/use-send-to-conversation';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { openExternalFromComputeNode } from '@sdk/entities/compute-node';
import { RemoteControlOptions } from '@src/components/remote-control/RemoteControlOptions';
import { cn } from '@src/lib/utils';
import { openArtifact } from '@src/components/artifacts/open-artifact';
import { useOpenGitShare, type OpenShareOutcome } from './asset-review/use-open-git-share';
import { ShareReplyCard } from './ShareReplyCard';
import type { WorkerType } from './conversation-session-constants';
import { PromptCallCard } from './PromptCallCard';
import { MessageFormCard } from './MessageFormCard';
import { FormAnswersCard } from './FormAnswersCard';
import type { AnswersEntry, MessageForm } from './message-form';
import type { ProcessCall, ReturnedValue } from '@sdk';
import { messageDirection } from './message-direction';
import { automateMessageTask } from './AutomateMessage';
import { useIsMobile } from '@src/hooks/use-mobile';

/** How long a sender may delete their own message on a hub conversation — the backend's
 *  `OWN_MESSAGE_DELETE_WINDOW`; the hub enforces it. */
const OWN_MESSAGE_DELETE_WINDOW_MS = 15 * 60 * 1000;
const NO_IDS: ReadonlyArray<string> = [];

/** Single Download affordance for a message whose body bundle hasn't been
 *  pulled yet. One click materializes every attachment (files + entities) —
 *  they all ride in one bundle. Badge shows the asset count; the tooltip lists
 *  the typeids + filenames it will fetch. */
export function DownloadAttachmentsButton({
  count,
  labels,
  typeChips,
  uploading,
  downloading,
  onDownload,
}: {
  count: number;
  labels: string[];
  typeChips: AttachmentTypeChipView[];
  uploading: boolean;
  downloading: boolean;
  onDownload: () => void;
}) {
  const { t } = useLingui();
  const disabled = uploading || downloading;
  const sub = uploading
    ? t`Uploading…`
    : downloading
      ? t`Downloading…`
      : t`Download ${count} ${count === 1 ? 'attachment' : 'attachments'}`;
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={disabled ? undefined : onDownload}
      data-testid="download-attachments-button"
      title={labels.length ? labels.join('\n') : t`Download attachments`}
      className={cn(
        'flex w-full max-w-[360px] items-center gap-3 rounded-lg border border-dashed px-3 py-2.5 text-start transition-colors',
        uploading
          ? 'cursor-not-allowed border-border bg-background opacity-50'
          : downloading
            ? 'cursor-default border-primary/60 bg-background'
            : 'cursor-pointer border-primary/60 bg-background hover:bg-muted/40',
      )}
    >
      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded bg-primary/10 text-primary">
        {downloading ? <Loader2 className="h-5 w-5 animate-spin" /> : <Download className="h-5 w-5" />}
      </div>
      <div className="flex min-w-0 flex-col">
        <span className="truncate text-sm font-medium text-foreground">
          <Trans>
            {count} {count === 1 ? 'asset' : 'assets'} attached
          </Trans>
        </span>
        <span className="text-[11px] uppercase tracking-wide text-muted-foreground">{sub}</span>
        {typeChips.length > 0 && (
          <span className="mt-1 flex flex-wrap gap-1" aria-label={t`Attached asset types`}>
            {typeChips.map((chip) => {
              const Icon = chip.type === 'file' ? File : iconForEntity(chip.type);
              return (
                <span
                  key={chip.key}
                  data-testid={`download-asset-type-chip-${chip.type}`}
                  className="inline-flex h-5 max-w-full items-center gap-1 rounded-full border border-border bg-muted/50 px-2 text-[10px] font-medium leading-none text-muted-foreground"
                >
                  <Icon className="h-3 w-3 shrink-0" />
                  <span className="truncate">{chip.label}</span>
                  {chip.count > 1 && <span className="tabular-nums">x{chip.count}</span>}
                </span>
              );
            })}
          </span>
        )}
      </div>
    </button>
  );
}

interface FlowMessageBubbleProps {
  messageId: string;
  /** The FlowMessage entity, supplied by the parent's batched conversation
   *  query (one request for all messages, replacing the per-bubble fetch).
   *  When omitted the bubble falls back to fetching by id. */
  fm?: FlowMessage | null;
  /** Show the original email envelope the stream inbox projection stamped on the message. */
  showEmailHeaders?: boolean;
  timestamp: string;
  task?: ITask | null;
  /** The conversation's headless run + its live status, resolved once by the
   *  parent and shared across bubbles. Drive the per-message run-status
   *  one-liner that replaces "Execute" once the prompt is executed. */
  run?: AgenticProcess | null;
  runStatus?: WorkerStatus | null;
  /** Open this message's executed run in the conversation drawer's Runs tab. */
  onOpenRun?: (processId: string) => void;
  /** Shows the automation that wrote this message beside it; without it, on the Automations page. */
  onOpenAutomation?: (messageId: string) => void;
  /** Per-message Implement Plan handler. The bubble itself decides whether to
   *  render the chip (spec present + recipient role) — pass the raw messageId
   *  callback and the bubble binds it. */
  onImplementPlan?: (messageId: string) => void;
  /** When a plan-implementation session already exists for this conversation
   *  (or is in-flight), the bubble shows an "Open Plan Implementation Session"
   *  link instead of the Implement Plan chip. */
  onOpenPlanSession?: () => void;
  /** Open the spec's markdown in an editable Milkdown view. The bubble looks
   *  up its own Spec TypeId and calls back with the id. */
  onViewPlan?: (specId: string) => void;
  /** Render the bubble as a local draft — replaces the message view with the
   *  MessageComposer in draft mode (always-editable, attach File/Asset/Repo,
   *  Send/Discard). */
  isDraft?: boolean;
  /** Called after the draft was sent or discarded so the parent can refetch. */
  onDraftSent?: () => void;
  /** Drives the visual selection ring + Context drawer tab. */
  isSelected?: boolean;
  /** Click on the bubble fires this so the parent can mark this message selected. */
  onSelect?: () => void;
  /** True when the local user owns the parent conversation (initiated_by). The
   *  conversation owner may delete ANY message, at any time. */
  isConversationOwner?: boolean;
  /** Delete this message everywhere. The bubble only wires it through when the local user is
   *  allowed: the conversation owner, or the message's sender for `OWN_MESSAGE_DELETE_WINDOW_MS`. */
  onDeleteMessage?: (messageId: string) => void;
  /** The conversation lives on the hub, so a delete removes the message for everyone in it. */
  deleteForEveryone?: boolean;
  /** Every id this account sends under (cloud user, local user) — the backend's `User.self_ids`. */
  selfIds?: ReadonlyArray<string | null | undefined>;
  participants?: ConversationParticipant[];
  /** True once the parent has resolved the canonical hub roster (success
   *  OR explicit failure). The bubble only escalates to the UNRESOLVED
   *  alert label when `rosterReady` is true — otherwise it falls through
   *  to the soft cushions (sender_name, creator, 'unknown') so legitimate
   *  load windows don't flash the alert glyph. */
  rosterReady?: boolean;
  /** True when the parent conversation is a helpdesk (support) ticket.
   *  Staff replies are masked to a single brand identity and the real
   *  responder's `sender_id` is intentionally absent from the guest's roster,
   *  so we suppress the unresolved-sender alert and its telemetry. */
  isHelpdesk?: boolean;
  /** On a help-desk ticket: the person asking. Every other sender shows as the desk, to everyone. */
  requesterId?: string | null;
  /** On a help-desk ticket: the desk's name, as the hub wrote it on its own lines. */
  deskName?: string | null;
  /** The parent conversation's title — names a new conversation this message is forwarded into. */
  conversationTitle?: string | null;
  /** What the conversation's app puts under this message: its buttons, what a press does, and what it draws itself. */
  appWidget?: {
    buttons: readonly AppAction[];
    press: (action: AppAction, words: string) => Promise<void>;
    view: ReactNode;
  } | null;
  /** The viewer's hub user id. A hub-mirrored row names its sender by hub
   *  id while a locally written row names the local user, so "this is me"
   *  has to accept both — otherwise my own replies wear two names. */
  viewerCloudUserId?: string | null;
  /** Project shell to use when opening asset entity attachments. */
  attachmentProjectId?: string | null;
  /** Staged MessageAttachment rows for THIS message (parent-resolved via the
   *  conversation-wide query). Drive the dashed staged chips + review modal. */
  messageAttachments?: MessageAttachment[];
  /** What the conversation's channel can do (`ChannelSpec` traits) — gates Reply and React.
   *  `native`: Flowpad's own chat, where any sent message can be answered by its id; a channel
   *  reply instead needs the message's source record (`fm.origin`). */
  channelTraits?: {
    quotes?: boolean;
    reacts?: boolean;
    answersInvites?: boolean;
    native?: boolean;
    /** What the channel's addresses are: what finds its people among the contacts. */
    addressKind?: AddressKind;
  } | null;
  /** The view looks people up once and hands every bubble the lookup. */
  known?: PersonLookup;
  /** Offer "Automate messages like this" on it. Received messages only. */
  canAutomate?: boolean;
  /** The session building an automation from this message (`useMessageSessions`). */
  automateSession?: AgenticProcess | null;
  /** The session an automation started on this message (`useMessageAutomationSessions`). */
  automationSession?: AgenticProcess | null;
  /** The session started by hand from this message's ⋮ menu (`useMessageSessions`). */
  session?: AgenticProcess | null;
  /** Remove that session's chip from this message (its X). */
  onDetachSession?: (session: AgenticProcess, messageId: string) => void;
  /** Where this message, come in on a channel, is on its way to an answer (`message-lifecycle`). */
  lifecycle?: Lifecycle | null;
  /** The message this one quotes, resolved by the parent from the loaded list. */
  quoted?: { sender: string; text: string; onJump?: () => void } | null;
  /** Answer this message from the composer — set only when the channel replies (`ChannelSpec.replies`). */
  onReply?: (fm: FlowMessage) => void;
  /** The task made from this message ("Task it"), resolved by the parent's one per-conversation query. */
  messageTask?: Task | null;
  /** "Task it": make this message a task. Omitted → no control (drafts, system rows). */
  onTaskIt?: (fm: FlowMessage) => void;
  /** Who the message's task can be handed to from here (the conversation's members) and who I am. */
  taskPeople?: TaskPeople;
  /** Start a worker pinned to a message (its ⋮ menu). Omitted → no worker bar (drafts). */
  onLaunchWorker?: (messageId: string, worker: WorkerType) => void;
  /** A prompt call riding this message (parsed once by the parent): its answer once the receiver
   *  replied, and whether it is running on this machine right now. */
  /** The form this message carries, with its answers (oldest → newest). */
  messageForm?: { form: MessageForm; answers: AnswersEntry[] } | null;
  /** The answers this message carries; `latest`: the newest for its form. */
  formAnswers?: { entry: AnswersEntry; form: MessageForm | null; latest: boolean } | null;
  promptCall?: { call: ProcessCall; answer: ReturnedValue | null; running: boolean } | null;
  /** The conversation's other participant — the machine a prompt call I send runs on. */
  callPeerName?: string | null;
  /** Same sender as the bubble above, moments later — drawn without avatar and name. */
  continuation?: boolean;
  /** The feed's last message: its Reply / Forward stay under it (an earlier one shows them on hover). */
  latest?: boolean;
  /**
   * A Remote control conversation: each line is who its `sender_name` says. On the machine the
   * owner's lines and the assistant's carry the same sender id, so the id cannot tell them apart.
   */
  honourSenderName?: boolean;
  /** The assistant's question: its options as buttons, the picked one filled; a click answers with it. */
  remoteControlQuestion?: { options: string[]; picked: string | null; onPick?: (option: string) => void } | null;
}

export function FlowMessageBubble({
  messageId,
  fm: fmProp,
  timestamp,
  task,
  run,
  runStatus,
  onOpenRun,
  onOpenAutomation,
  onImplementPlan,
  onOpenPlanSession,
  onViewPlan,
  isDraft,
  onDraftSent,
  isSelected,
  onSelect,
  isConversationOwner = false,
  onDeleteMessage,
  deleteForEveryone = false,
  selfIds = NO_IDS,
  participants,
  rosterReady = false,
  isHelpdesk = false,
  requesterId = null,
  deskName = null,
  conversationTitle,
  appWidget = null,
  viewerCloudUserId = null,
  attachmentProjectId,
  messageAttachments,
  messageTask = null,
  onTaskIt,
  taskPeople,
  onLaunchWorker,
  promptCall = null,
  messageForm = null,
  formAnswers = null,
  callPeerName = null,
  continuation = false,
  latest = true,
  honourSenderName = false,
  remoteControlQuestion = null,
  showEmailHeaders = false,
  channelTraits = null,
  known,
  lifecycle = null,
  canAutomate = false,
  automateSession = null,
  automationSession = null,
  session = null,
  onDetachSession,
  quoted = null,
  onReply,
}: FlowMessageBubbleProps) {
  // Prefer the FlowMessage handed down from the parent's batched conversation
  // query; fall back to a per-id fetch only when it wasn't provided (so the
  // bubble still works in isolation). Passing null to useEntity disables the
  // fetch — the same pattern the creator lookup below uses.
  const { data: fetchedFm } = useEntity<FlowMessage>(fmProp ? null : new TypeId(FlowMessage.type, messageId));
  // A phone reads and replies; forwarding is desktop work.
  const mobile = useIsMobile();
  const fm = fmProp ?? fetchedFm;
  // Our click shows at once; the server's answer (or the projection's next update) is the truth.
  const [reactions, setReactions] = useState(fm?.reactions ?? []);
  const [reactError, setReactError] = useState<string | null>(null);
  useEffect(() => setReactions(fm?.reactions ?? []), [fm?.reactions]);
  const handleReact = useCallback(
    async (emoji: string, remove: boolean) => {
      if (!fm) return;
      setReactError(null);
      try {
        setReactions(await fm.react(emoji, remove));
      } catch (e) {
        setReactError(e instanceof Error ? e.message : String(e));
      }
    },
    [fm],
  );
  // Resolve the message author via `created_by`. Used as the sender-name
  // fallback for messages that carry no `sender_id`/`sender_name` — notably
  // the invitation-kind placeholder, whose author is the inviter.
  // `created_by` can be a non-entity sentinel (e.g. "system") for hub-authored
  // messages — guard so the TypeId constructor doesn't throw on those.
  // A message names its sender (``sender_name``, stamped by the hub); the creator's user record is
  // only the fallback label — and another user's record need not be readable.
  const needsCreator = !fm?.sender_name?.trim();
  const { data: creator } = useEntity<User>(
    needsCreator && fm?.created_by && isValidIdentifier(fm.created_by) ? new TypeId(User.type, fm.created_by) : null,
  );
  // An agent's own sent copies are authored by the Agent (never a roster member,
  // so the roster tiers below cannot name it). Resolve the Agent so an empty
  // wire name does not read as the "roster says no" alert.
  const sender = fm ? senderOf(fm) : null;
  const agentSenderId = sender?.kind === SenderKind.Agent ? (sender.id ?? '') : '';
  const agentSenderTypeId = useMemo(
    () => (isValidIdentifier(agentSenderId) ? new TypeId(Agent.type, agentSenderId) : null),
    [agentSenderId],
  );
  const { data: agentSender } = useEntity<Agent>(agentSenderTypeId);
  const { localUser, updateName } = useLocalUser();
  const { t } = useLingui();
  // `created_by` on receiver-materialized rows is whoever ran the local sync
  // (the recipient), not the author. A creator that resolves to the LOCAL
  // user on a message the local user didn't send is exactly that artifact —
  // never a sender signal, so the creator cushion must not surface it (it
  // rendered received messages as authored by the recipient's own profile
  // name, e.g. the local git user.name).
  const creatorIsLocalArtifact = !!(
    creator?.id &&
    localUser?.id &&
    creator.id === localUser.id &&
    fm?.sender_id !== localUser.id
  );
  const { navigation, currentDock } = useDockNavigation();
  const [overrideName, setOverrideName] = useState<string | null>(null);
  // The single attachment surface: per-file chip state + url, the live progress
  // bar, the per-message download-error slot, and the one download entrypoint.
  // Replaces the inline chipState / bundle-chip / handleDownloadBody wiring.
  const {
    items: attachmentItems,
    entities,
    downloaded,
    missingAttachments,
    assetCount,
    assetLabels,
    assetTypeChips,
    progress,
    error: downloadError,
    dismissError: dismissDownloadError,
    downloading,
    bodyStatus: attachmentBodyStatus,
    attempts: downloadAttempts,
    download: handleDownloadBody,
  } = useAttachments(fm, messageId);

  // Hoisted above the early returns (hook count — see the telemetry note below).
  // A group parent whose member task is attached to this same message is
  // context, not the ask: it ships, but its chip is suppressed.
  const parentTaskIds = useAttachedParentTaskIds(entities);

  // Forward-to-another-conversation. Hoisted above the early returns (hook
  // count). The dialog's `commit` override POSTs the backend forward action —
  // the backend clones the message (cloned_from_id provenance, copied
  // attachment bytes) — instead of the default add_message send.
  const ensureCloudLogin = useCloudLoginGate();
  const [forwardOpen, setForwardOpen] = useState(false);
  const [senderCardOpen, setSenderCardOpen] = useState(false);
  const forwardSource = useMemo(() => {
    if (!forwardOpen || !fm) return null;
    const firstLine = (fm.text ?? '').trim().split('\n')[0]?.slice(0, 60);
    return messageForwardShareSource({ label: firstLine || 'Message', conversationTitle });
  }, [forwardOpen, fm, conversationTitle]);
  const commitForward = useCallback(
    async (target: SendTarget) => {
      const convId =
        target.kind === 'existing'
          ? target.conversationId
          : (await createConversationForShare(target.params, { ensureCloudLogin })).conversation_id;
      await forwardMessage(messageId, convId);
      return convId;
    },
    [messageId, ensureCloudLogin],
  );

  // Unresolved-sender telemetry. Hoisted ABOVE the early returns so the hook
  // count is identical on every render (a useEffect after ``if (!fm) return``
  // / ``if (isDraft) return`` would run only on some renders → React's
  // "Rendered more hooks than during the previous render" crash). The body is
  // guarded: it fires only once ``fm`` exists, it's not a draft, the label
  // resolved to the alert sentinel, and the roster has actually loaded.
  // ``displayName`` is computed further below; recompute the alert condition
  // here from the same inputs so this can live before that code.
  const unresolvedSenderId =
    fm &&
    !isDraft &&
    !isHelpdesk &&
    fm.sender_id &&
    rosterReady &&
    !participantLabelByUserId(participants, fm.sender_id) &&
    messageDirection(fm, localUser?.id) !== 'sent' &&
    !fm.sender_name?.trim() &&
    (creatorIsLocalArtifact || !(creator?.name?.trim() || creator?.email?.trim()))
      ? fm.sender_id
      : null;
  useEffect(() => {
    if (!unresolvedSenderId) return;
    warnUnresolvedSender(unresolvedSenderId, fm?.conversation_id ?? null, participants?.length ?? 0);
  }, [unresolvedSenderId, fm?.conversation_id, participants?.length]);

  if (!fm) {
    // The pointer to this FlowMessage is in the conversation.jsonl, but the
    // entity itself hasn't been materialised locally yet (it lands via the
    // hub bundle, which is fetched asynchronously). Show a thin placeholder
    // instead of returning null so the bubble doesn't disappear silently.
    return (
      <div className="flex gap-2 opacity-60">
        <div className="h-8 w-8 shrink-0 animate-pulse rounded-full bg-muted" />
        <div className="flex min-w-0 flex-1 flex-col gap-1 pt-1">
          <span className="text-[11px] italic text-muted-foreground/70">
            <Trans>Loading message…</Trans>
          </span>
        </div>
      </div>
    );
  }

  if (isDraft) {
    return (
      <MessageComposer
        draft={fm}
        conversationId={fm.conversation_id ?? undefined}
        onSent={onDraftSent}
        onAfterDiscard={onDraftSent}
      />
    );
  }

  // In a Remote control conversation the assistant's line is never mine, whatever id it was written under.
  const fromAssistant = honourSenderName && isRemoteControlAssistant(fm);
  const isCurrentUser =
    !fromAssistant &&
    isViewer(fm.sender_id, {
      email: '',
      cloudUserId: viewerCloudUserId,
      localUserId: localUser?.id ?? null,
    });
  // The conversation owner deletes any message; its sender, their own — on a hub conversation only
  // while it is fresh. `selfIds`, not `isCurrentUser`: a message a channel projected as ours names
  // the backend's local user, which `localUser` is not while signed in.
  const sentByMe = isCurrentUser || (!!fm.sender_id && selfIds.includes(fm.sender_id));
  const fresh = Date.now() - new Date(fm.occurredAt ?? 0).getTime() < OWN_MESSAGE_DELETE_WINDOW_MS;
  // Written on this computer: also Flowpad's own line while nobody is signed in, which names no sender.
  const postedHere = sentByMe || fm.outbound || (!fm.sender_id && !fm.origin && !deleteForEveryone);
  const canDelete = isConversationOwner || (sentByMe && (!deleteForEveryone || fresh));
  const hasCreator = !!(creator?.name?.trim() || creator?.email?.trim());
  const creatorLabel = !creatorIsLocalArtifact && hasCreator ? personName(creator) : null;
  // Identity is hub-authoritative — but the bubble must NOT flash the alert
  // glyph on legitimate gaps (cold-load before roster fetch returns,
  // departed members, cross-instance bundle imports). Tiered chain:
  //   0. a file opened by hand is the file's; a diagnosis is Flowpad's, whoever's machine sent it
  //   1. local self-edit override (always wins over a person's name)
  //   2. the desk brand on a help desk ticket — the hub masks `sender_name`
  //      to it, and that masking is the contract the requester is shown; the
  //      roster may still resolve the responder once they picked the ticket
  //      up, so the brand has to outrank it. INTERIM: the guest's roster
  //      should carry the brand hub-side.
  //   3. who the user knows them as (their contact, or the user's own name),
  //      then the roster by sender_id (canonical hub-authoritative label)
  //   4. it's me → my local profile name
  //   5. wire-stamped sender_name — soft cushion only; legitimate for
  //      messages from senders who left the roster or are on a different
  //      instance (bundle import). Not trusted as identity but better than
  //      blank for users.
  //   6. creator entity name (for invitation placeholders, system msgs)
  //   7a. UNRESOLVED — ONLY when sender_id is set AND the roster has
  //      confirmed loaded (rosterReady) AND none of the cushions matched.
  //      That's the "the hub roster says no, no other signal" case worth
  //      alerting on.
  //   7b. otherwise a short name from the sender id (roster still loading, no
  //      sender_id at all, etc.)
  const rosterLabel = fm.sender_id ? participantLabelByUserId(participants, fm.sender_id) : null;
  const wireSenderName = fm.sender_name?.trim() || null;
  // A ticket's side is read as its requester reads it, by everyone: every sender but the requester is the desk, or its
  // assistant. The hub signs what it relays as one of the two; only my own line may not have been to the hub yet.
  const deskBrand =
    isHelpdesk && (requesterId ? ticketSenderId(fm) !== requesterId : !isCurrentUser)
      ? isCurrentUser
        ? deskName || wireSenderName
        : wireSenderName || deskName
      : null;
  const diagnosisName = diagnosisSenderName(fm);
  // An automation wrote it: Flowpad is who says it, not the person it ran for.
  const automationMark = fm.writtenByAutomation;
  const openAutomation = () => {
    if (!automationMark) return;
    if (onOpenAutomation && fm.id) onOpenAutomation(fm.id);
    else navigation.openDock(DockPointer.forAutomations({ trigger: automationMark.trigger_id }));
  };
  // The person who wrote it: nobody for an agent, the assistant, or a brand that stands for nobody in particular.
  // For a diagnosis, whose computer ran it.
  const fromFile = fileSenderName(fm);
  const writer =
    fromFile || agentSender || fromAssistant || deskBrand ? null : personOf(fm, channelTraits?.addressKind, participants);
  const { knownAs, isMe: fromMyAccount } = known?.(writer) ?? {};
  let displayName: string;
  if (fromFile) {
    displayName = fromFile;
  } else if (diagnosisName) {
    displayName = diagnosisName;
  } else if (automationMark) {
    displayName = FLOWPAD;
  } else if (overrideName) {
    displayName = overrideName;
  } else if (honourSenderName && wireSenderName) {
    displayName = wireSenderName;
  } else if (deskBrand) {
    displayName = deskBrand;
  } else if (knownAs) {
    displayName = knownAs;
  } else if (rosterLabel) {
    displayName = rosterLabel;
  } else if (isCurrentUser) {
    displayName = localUser?.name?.trim() || t`You`;
  } else if (wireSenderName) {
    displayName = wireSenderName;
  } else if (agentSender?.name?.trim()) {
    displayName = agentSender.name.trim();
  } else if (creatorLabel) {
    displayName = creatorLabel;
  } else if (fm.sender_id && rosterReady && !isHelpdesk) {
    displayName = unresolvedSenderLabel(fm.sender_id);
  } else {
    displayName = personName({ user_id: fm.sender_id });
  }

  // When task is present, role tracks the original task initiator (sender) vs
  // recipient. For project-scoped conversations (no task), use the local user
  // as the "sender" perspective.
  const role: 'sender' | 'recipient' = task
    ? fm.sender_id && task.shared_by_id && fm.sender_id === task.shared_by_id
      ? 'sender'
      : 'recipient'
    : isCurrentUser || fromMyAccount
      ? 'sender'
      : 'recipient';

  // The invitation-kind placeholder stores the target conversation's TypeId
  // in `text` (the hub reuses Invitation.message as a conv-id pointer). That
  // string is plumbing, not a message — never render it as bubble content.
  const isConvIdPointer = !!fm.conversation_id && fm.text === `conversation-${fm.conversation_id}`;
  // `@name` of the people this message tags reads in bold; a message that tags the reader is tinted too.
  const mentionedNames = namesOfMentioned(fm.mentions, participants);
  const mentionsViewer = !!viewerCloudUserId && !!fm.mentions?.includes(viewerCloudUserId);
  // A message that carries a value to be drawn by (`card.value.json`, on this machine) is that value's
  // card (MessageValueCard) instead of its text, which stays the fallback.
  const localFile = (match: (filename: string) => boolean) =>
    dataContext.caps.localFiles
      ? (attachmentItems.find((i) => match(i.filename) && !!i.localPath)?.localPath ?? null)
      : null;
  const cardPath = localFile((name) => name === CARD_FILE);
  // An app message (`fm.app`, set only for a message posted on this machine) is its nano-app's block
  // (MessageWidget), opened with the message's own state key; its text — the app's header as text — stays the fallback.
  const appPath = fm.app ? localFile((name) => name === APP_FILE) : null;
  // A nano-app another person sent: its bytes are here, but it was not posted on this machine, so it is foreign
  // HTML — shown scripts-only, never with this person's API.
  const receivedAppPath = !fm.app && !isCurrentUser ? localFile((name) => name === APP_FILE) : null;
  const messageApp = appPath ?? receivedAppPath;
  // The value the app opens on: handed to a received app; one of this machine reads it through its key.
  const appValuePath = messageApp ? localFile((name) => name.endsWith('.value.json') && name !== CARD_FILE) : null;
  const isHelpRequest = messageKind(fm) === FlowMessageKind.HELP_REQUEST;
  // A help request sent before its diagnosis ended: the line saying so is drawn live (RequestDiagnosisStatus).
  const requestText = textBeforeDiagnosis(fm);
  const message: ConversationMessage = {
    role: diagnosisName ? 'recipient' : role,
    content: isConvIdPointer || cardPath || appPath ? '' : (requestText ?? fm.text ?? ''),
    sender_id: diagnosisName ? FlowMessageKind.DIAGNOSIS : (fm.sender_id ?? ''),
    timestamp,
  };

  // Files + entities (Skill / Markdown / Spec) come from the single
  // `useAttachments` surface, along with the message-level `downloaded` flag.
  // `prompt` entities render via the attachment-actions row's
  // PromptAttachmentPreview (inside MessageBubble), not as generic chips; the
  // rest ride in the body bundle and only render as live chips once `downloaded`.
  // Prompt entities render in the attachment-actions row; a group parent whose
  // member task is attached here renders not at all (`parentTaskIds`, above).
  const otherEntities = entities.filter(
    (t) =>
      t.type !== Prompt.type &&
      !(t.type === Task.type && parentTaskIds.has(String(t.id))) &&
      !isAttachmentMissing(fm, { attachment_type: AttachmentType.TYPE_ID, data: t.toString() }),
  );
  // A help request asked of someone: its task lives in the bar above the composer (HelpRequestBar), not here.
  const helpTask =
    messageTask?.kind === TaskKind.VIBE && isHelpRequest ? messageTask : null;
  const hasAttachments = attachmentItems.length > 0 || entities.length > 0;
  const bodyStatus = fm.body_status ?? BodyStatus.NA;
  const hasBody = bodyStatus !== BodyStatus.NA;
  // The hub marked a received body FAILED (e.g. its stored copy was lost): say why
  // instead of offering a download that can only 404.
  const bodyFailed = bodyStatus === BodyStatus.FAILED && !downloaded && !fm.outbound;

  // A transcript-only share renders a fully blank bubble without this note:
  // an attachment-only send has no text, and the structural TYPE_ID self-refs
  // are filtered too.
  //
  // A shared session used to need a "see the Context tab" note here, because
  // its transcript rode as a hidden raw file and produced no chip at all. It is
  // an ordinary entity attachment now, so it renders as its own chip like every
  // other shared entity and needs no special-case copy.

  // One click pulls the whole bundle (files + entities). Downloads STAGE into
  // the message's record-data dir — no project mapping needed; installing into
  // a project is the review modal's explicit step.
  const triggerDownload = () => void handleDownloadBody();

  // Image attachments whose bytes are already local render as image cards right
  // away — viewing or downloading a picture needs no project context, so they
  // skip staging entirely (the backend never stages image/video files). This is
  // what the sender sees the instant they send (their bytes are already on
  // disk): the picture itself, not a "Download" button.
  const localImageItems = attachmentItems.filter(
    (i) => i.state === AttachmentChipState.Downloaded && !!i.url && isImagePath(i.filename),
  );
  // Staged/installed RAW FILE chips (the OS-file-picker lane). A received file
  // is staged as a MessageAttachment (asset_type='file') and rides the same
  // download→review→install lifecycle as asset entities — no project gate:
  // review/install resolve their own target. Images never get a staged row.
  // What the review lists: everything the message carries except a help request's own carrier (plumbing).
  const reviewAttachments = (messageAttachments ?? []).filter((ma) => ma.name !== HELP_REQUEST_FILE);
  const fileAttachments = reviewAttachments.filter(
    (ma) => ma.asset_type === 'file' && !(cardPath && ma.name === CARD_FILE),
  );
  const stagedFileNames = new Set(fileAttachments.map((ma) => ma.name ?? ''));
  // The SENDER's own downloaded files have no staged MA row (staging happens on
  // receive/unpack). Render them ungated so the sender sees their file
  // immediately — open/reveal work off the local path, no project needed.
  const senderLocalItems = attachmentItems.filter(
    (i) =>
      i.state === AttachmentChipState.Downloaded &&
      !localImageItems.includes(i) &&
      !stagedFileNames.has(i.filename) &&
      i.filename !== HELP_REQUEST_FILE &&
      i.filename !== CARD_FILE,
  );
  // A value of a kind (`*.value.json`) is the same chip on both ends: the sender's own is not a file card.
  const isLocalValue = (i: (typeof attachmentItems)[number]) =>
    !!i.localPath && editorForPath(i.localPath) === AssetEditor.VALUE;
  const senderLocalValueItems = senderLocalItems.filter(isLocalValue);
  const senderLocalFileItems = senderLocalItems.filter((i) => !isLocalValue(i));
  // The "Download N" button must not re-count what's already surfaced without a
  // download: images shown inline above, and prompt entities (previewed in the
  // prompt row, materialized on Approve & Execute).
  const promptEntityCount = entities.filter((t) => t.type === Prompt.type).length;
  const pendingAssetCount = assetCount - localImageItems.length - promptEntityCount;

  const progressPct = progress && progress.bytesTotal > 0 ? Math.round(progress.fraction * 100) : null;

  // The diagnosis rides a help request twice, as a record and as a file: the file is the one shown.
  const diagnosisFileShown = [
    ...fileAttachments.map((ma) => ma.name),
    ...senderLocalValueItems.map((i) => i.filename),
  ].includes(DIAGNOSIS_FILE);
  const shownEntities = otherEntities.filter(
    (t) =>
      !(diagnosisFileShown && t.type === FlowpadDiagnosis.type) &&
      !(t.type === Task.type && String(t.id) === helpTask?.id),
  );
  const entityChips = shownEntities.map((typeId) => (
    <MessageEntityChip
      key={`asset:${typeId.type}-${typeId.id}`}
      typeId={typeId}
      conversationId={fm.conversation_id ?? ''}
      projectId={attachmentProjectId}
      // Entity chips need no project context: staged chips open the
      // review modal, installed chips navigate by TypeId. `downloaded`
      // alone unhides them (file chips keep the project gate).
      forceShow={downloaded}
      attachment={messageAttachments?.find((ma) => ma.asset_type === typeId.type && ma.asset_id === String(typeId.id))}
      // The whole message's attachments — the review modal lists them
      // all on the left, with the clicked chip pinned + selected.
      siblingAttachments={reviewAttachments}
      carried={fm.attachment?.find((a) => String(a.data ?? '') === `${typeId.type}-${typeId.id}`)?.prompt_preview}
    />
  ));
  const fileChips = fileAttachments
    .sort((a, b) => byContextOrder(a.name, b.name))
    .map((ma) =>
      ma.name?.toLowerCase().endsWith('.flowmsg') ? (
        <FlowmsgFileChip key={`file:${ma.id}`} attachment={ma} projectId={attachmentProjectId} />
      ) : (
        <MessageFileChip
          key={`file:${ma.id}`}
          attachment={ma}
          localPath={attachmentItems.find((i) => i.filename === ma.name)?.localPath}
          projectId={attachmentProjectId}
          siblingAttachments={reviewAttachments}
        />
      ),
    );
  const localValueChips = senderLocalValueItems
    .sort((a, b) => byContextOrder(a.filename, b.filename))
    .map((item) => <LocalValueChip key={item.key} filename={item.filename} localPath={item.localPath ?? ''} />);

  const attachmentFooter =
    hasAttachments || downloadError ? (
      <div className="mt-2 space-y-1.5">
        {progress && (
          <div className="flex items-center gap-2">
            <div className="h-1 flex-1 overflow-hidden rounded-full bg-muted">
              <div
                className={cn('h-full rounded-full bg-primary transition-all', progressPct === null && 'animate-pulse')}
                style={{ width: progressPct === null ? '100%' : `${progressPct}%` }}
              />
            </div>
            <span className="text-[10px] tabular-nums text-muted-foreground">
              <Trans>{progress.phase === 'upload' ? 'Uploading' : 'Downloading'}</Trans>
              {progressPct === null ? '…' : ` ${progressPct}%`}
            </span>
          </div>
        )}
        {/* Locally-available images always render as image cards — no project
            gate, no download step. The sender sees them immediately. */}
        {localImageItems.map((item) => (
          <LocalAttachmentChip
            key={item.key}
            url={item.url ?? ''}
            filename={item.filename}
            state={item.state}
            localPath={item.localPath}
          />
        ))}
        {/* Entity chips render as soon as the entity resolves locally — no
            body-download/login round-trip for a same-machine forward (the
            entity is already on disk). A not-yet-local (cross-user) entity stays
            hidden until the bundle is downloaded (`forceShow`), where the
            DownloadAttachmentsButton below still drives materialization.
            Received raw files: dashed staged chip → review modal → install
            (solid). No project gate — the review modal resolves the target. */}
        <MessageAttachmentsChip chips={[...entityChips, ...fileChips, ...localValueChips]} />
        {/* Sender's own local files (no staged row): open/reveal off local_path. */}
        {senderLocalFileItems.map((item) => (
          <LocalAttachmentChip
            key={item.key}
            url={item.url ?? ''}
            filename={item.filename}
            state={item.state}
            localPath={item.localPath}
          />
        ))}
        {senderLocalFileItems.length > 1 && (
          <a
            href={localBundleUrl(messageId)}
            download
            className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Download className="h-3 w-3" />
            <Trans>Download all attachments</Trans>
          </a>
        )}
        {(missingAttachments.length > 0 || downloadError || bodyFailed) && (
          <div
            data-testid={downloaded ? 'partial-attachments-status' : 'attachment-download-error'}
            className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"
          >
            {downloaded ? (
              <Trans>Downloaded</Trans>
            ) : bodyFailed ? (
              fm.body_error || <Trans>The attachments of this message could not be delivered.</Trans>
            ) : (
              <Trans>Could not download</Trans>
            )}
            <AttachmentDownloadWarning
              attachments={missingAttachments}
              error={downloadError ?? (bodyFailed ? fm.body_error : null)}
              info={{
                messageTime: fm?.sent_at ?? timestamp,
                deliveredAt: fm?.delivered_at,
                updatedAt: fm?.updated_date,
                lastAttemptAt: downloadAttempts.lastAttemptAt,
                lastSuccessAt: downloadAttempts.lastSuccessAt,
                attemptCount: downloadAttempts.count,
                bodyStatus: attachmentBodyStatus,
                downloaded,
                messageId,
              }}
              downloading={downloading}
              onDownload={triggerDownload}
            />
            {downloadError && (
              <button type="button" onClick={dismissDownloadError} aria-label={t`Dismiss download error`}>
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        )}
        {/* Download button ONLY while bytes are still remote. Once downloaded,
            files render as staged chips above and entities as chips — nothing
            left to pull, so no project-less dead-end button (the SAPAK bug). */}
        {!bodyFailed && hasBody && !downloaded && pendingAssetCount > 0 ? (
          <DownloadAttachmentsButton
            count={pendingAssetCount}
            labels={assetLabels}
            typeChips={assetTypeChips}
            uploading={bodyStatus === BodyStatus.UPLOADING}
            downloading={downloading}
            onDownload={triggerDownload}
          />
        ) : null}
        {!dataContext.caps.terminals &&
          fm.conversation_id &&
          shownEntities.some((entity) => TESTABLE_TYPES.has(entity.type)) && (
            <RunSkillOnHomeMachine conversationId={fm.conversation_id} />
          )}
      </div>
    ) : null;

  // The attachment block (when present) + the per-message context-process control
  // (self-gates to advanced mode; renders nothing otherwise — empty fragment is
  // inert in MessageBubble's inline `{footer}` slot).
  // A channel message's file whose bytes never came (the provider's link expired first): named,
  // never offered as a download — there is no body bundle to pull.
  const lostChannelFiles = fm?.origin
    ? (fm.attachment ?? []).filter((a) => a.attachment_type === AttachmentType.FILE && !a.local_path)
    : [];
  // Under a plain answer and an app; a run's card says it in its own lines (MessageValueCard).
  const automationNote = automationMark && (
    <AutomationNote why={fm.is_private ? '' : automationMark.why} onOpen={openAutomation} />
  );
  const footer = (
    <>
      {requestText !== null && fm.conversation_id && <RequestDiagnosisStatus conversationId={fm.conversation_id} />}
      {promptCall && (
        <PromptCallCard
          {...promptCall}
          messageId={messageId}
          conversationId={fm.conversation_id ?? ''}
          role={isCurrentUser ? 'sender' : 'recipient'}
          otherName={(isCurrentUser ? callPeerName : fm.sender_name) || t`the other participant`}
        />
      )}
      {messageForm && (
        <MessageFormCard
          form={messageForm.form}
          answers={messageForm.answers}
          messageId={messageId}
          conversationId={fm.conversation_id ?? ''}
          isMine={isCurrentUser}
          otherName={(isCurrentUser ? callPeerName : fm.sender_name) || t`the other participant`}
        />
      )}
      {formAnswers && (
        <FormAnswersCard
          entry={formAnswers.entry}
          form={formAnswers.form}
          answererName={fm.sender_name || t`They`}
          canChange={isCurrentUser && formAnswers.latest}
        />
      )}
      {cardPath && (
        <MessageValueCard
          localPath={cardPath}
          fallback={fm.text ?? ''}
          foreign={!postedHere}
          automation={automationMark}
          automationNote={automationNote}
          onOpenAutomation={openAutomation}
        />
      )}
      {messageApp && fm.id && fm.conversation_id && (
        <MessageWidget
          path={messageApp}
          messageId={fm.id}
          conversationId={fm.conversation_id}
          title={fm.text ?? undefined}
          received={!appPath}
          valuePath={appValuePath}
        />
      )}
      {appWidget?.view && <div className="mt-1.5">{appWidget.view}</div>}
      {!cardPath && automationNote}
      {!!appWidget?.buttons.length && (
        <ActionButtons actions={appWidget.buttons} run={appWidget.press} testId="message-action" className="mt-1.5" />
      )}
      {/* An app message's files are the app and its value: the block shows them, ⋮ opens the value. */}
      {!messageApp && attachmentFooter}
      {lostChannelFiles.map((a) => (
        <p
          key={a.data}
          className="mt-1 flex items-center gap-1 text-xs text-muted-foreground"
          data-testid="channel-file-lost"
        >
          <File className="h-3 w-3" />
          {t`${attachmentFileName(a)} — not downloaded (the link expired)`}
        </p>
      ))}
      <MessageRunStatus fm={fm} run={run ?? null} runStatus={runStatus} onOpenRun={onOpenRun} />
    </>
  );

  const canForward = !mobile && !fm.is_draft && fm.kind !== FlowMessageKind.INVITATION && !!fm.conversation_id;
  // What an app message keeps out of its body, offered in ⋮ instead.
  const appMenuItems: MessageMenuExtra[] | undefined = appPath
    ? [
        ...(canForward
          ? [{ key: 'forward', label: t`Forward`, icon: Forward, onSelect: () => setForwardOpen(true) }]
          : []),
        ...(appValuePath
          ? [
              {
                key: 'value',
                label: t`Open the value`,
                icon: Braces,
                onSelect: () => navigation.openDock(dockPointerForLocalFile(appValuePath)),
              },
            ]
          : []),
      ]
    : undefined;

  // An invitation to a Flowpad event the message carries: shown as the event, answerable by who it invites.
  const eventInvite = inviteOf(fm);
  // A calendar file (an invite) the message carries: shown as its event, answerable where the channel allows.
  const calendarFile = (fm.attachment ?? [])
    .map((a) => (a.attachment_type === AttachmentType.FILE ? String(a.data ?? '') : ''))
    .find((rel) => rel && editorForPath(rel) === AssetEditor.ICS);

  // A person's name opens their contact card, the user's own included (an agent's opens the agent).
  const personSender = !diagnosisName && !automationMark && canOpenContact(writer) ? { ...writer, name: displayName } : null;
  // A mail's address line, each by the name the user knows them by.
  const mailbox = (p: IUserProfile | null | undefined) =>
    profileLabel(
      p && {
        ...p,
        name:
          known?.({ channel: p.origin?.kind, address: p.address, address_kind: channelTraits?.addressKind }).knownAs ||
          p.name,
      },
    );

  return (
    <>
      {showEmailHeaders && fm.envelope && (
        <dl
          className="ms-10 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 text-[11px] text-muted-foreground"
          data-testid="email-message-headers"
        >
          <dt>
            <Trans>From</Trans>
          </dt>
          <dd className="truncate">{mailbox(fm.envelope.sender) || fm.sender_name || '—'}</dd>
          <dt>
            <Trans>To</Trans>
          </dt>
          <dd className="truncate">
            {(fm.envelope.recipients ?? []).map(mailbox).join(', ') || fm.receiver_address || '—'}
          </dd>
          <dt>
            <Trans>Subject</Trans>
          </dt>
          <dd className="truncate">{fm.envelope.subject || '—'}</dd>
          <dt>
            <Trans>Time</Trans>
          </dt>
          <dd>{new Date(fm.envelope.sent_at || timestamp).toLocaleString()}</dd>
        </dl>
      )}
      <MessageBubble
        message={message}
        flowMessageId={messageId}
        flowMessage={fm}
        run={run}
        task={task ?? undefined}
        senderName={displayName}
        sender={fromFile ? <FromFile says={fm.sender_name} /> : undefined}
        automatic={
          diagnosisName
            ? {
                Icon: iconForType(FlowpadDiagnosis.type),
                // Whose computer ran it: only a person this screen can name, never "You" or a stand-in for an unknown id.
                from: writer ? (knownAs ?? rosterLabel ?? wireSenderName) : null,
              }
            : automationMark
              ? { Icon: iconForType(Trigger.type), flowpad: true }
              : null
        }
        onSenderClick={
          agentSender
            ? () => navigation.openDock(agentSender.dockPointer)
            : personSender
              ? () => setSenderCardOpen(true)
              : undefined
        }
        onEditName={
          // A channel's sender is who they are on the channel — not a Flowpad name to edit.
          isCurrentUser && !diagnosisName && !automationMark && channelTraits?.native !== false
            ? (newName) => {
                setOverrideName(newName);
                void updateName(newName);
              }
            : undefined
        }
        onDeleteMessage={onDeleteMessage && canDelete ? () => onDeleteMessage(messageId) : undefined}
        deleteLocalCopyOnly={!!fm.origin && !deleteForEveryone}
        onForwardMessage={canForward ? () => setForwardOpen(true) : undefined}
        extraItems={appMenuItems}
        onLaunchWorker={onLaunchWorker && !fm.is_draft ? (worker) => onLaunchWorker(messageId, worker) : undefined}
        messageSession={
          session
            ? {
                name: resolveProcessDisplayName(session),
                onOpen: () => void navigation.openShellProcess(session.id),
                onDetach: onDetachSession ? () => onDetachSession(session, messageId) : undefined,
              }
            : null
        }
        taskIt={
          helpTask
            ? undefined
            : messageTask
              ? { onClick: () => navigation.openDock(messageTask.dockPointer), task: messageTask, people: taskPeople }
              : onTaskIt && !fm.is_draft
                ? { onClick: () => onTaskIt(fm) }
                : undefined
        }
        automate={
          // A rule never catches our own messages, so only a received one is an example to automate.
          canAutomate &&
          !fm.is_draft &&
          fm.kind !== FlowMessageKind.INVITATION &&
          messageDirection(fm, localUser?.id) === 'received'
            ? automateMessageTask(fm, currentDock)
            : undefined
        }
        automateSession={automateSession}
        automation={
          automationSession
            ? {
                name: automationSession.name || automationLineage(automationSession)?.name || t`Automation`,
                state: automationState(automationSession),
                onOpen: () => navigation.openDock(DockPointer.forProcessRuns({ run: automationSession.id })),
                value: openableValue(automationSession, navigation),
              }
            : undefined
        }
        onImplementPlan={onImplementPlan ? () => onImplementPlan(messageId) : undefined}
        onOpenPlanSession={onOpenPlanSession}
        onViewPlan={onViewPlan}
        footer={footer}
        isSelected={isSelected}
        onSelect={onSelect}
        quoted={quoted}
        reactions={reactions}
        onReact={channelTraits?.reacts && fm?.origin ? (emoji, remove) => void handleReact(emoji, remove) : undefined}
        onReply={onReply && fm && (channelTraits?.native ? !fm.is_draft : fm.origin) ? () => onReply(fm) : undefined}
        replyInThread={!channelTraits?.quotes}
        continuation={continuation}
        mentionsViewer={mentionsViewer}
        mentionedNames={mentionedNames}
        latest={latest}
        hoverOnly={!!helpTask}
      />
      {remoteControlQuestion && (
        <RemoteControlOptions question={remoteControlQuestion} onPick={remoteControlQuestion.onPick} />
      )}
      {fm.invite && (
        <div className="ms-10" data-testid="message-invite">
          <InviteCard
            invite={inviteFromMessage(fm.invite, displayName, fm.created_date)}
            layout="card"
            mine={isCurrentUser}
          />
        </div>
      )}
      {calendarFile && (
        <CalendarInviteCard fm={fm} file={calendarFile} canAnswer={!!channelTraits?.answersInvites && !!fm.origin} />
      )}
      {eventInvite && <EventInviteCard invite={eventInvite} />}
      <ShareReplyCard fm={fm} isMine={isCurrentUser} onForward={canForward ? () => setForwardOpen(true) : undefined} />
      {lifecycle && <MessageLifecycle lifecycle={lifecycle} />}
      {reactError && (
        <p className="ms-10 text-xs text-destructive" role="alert" data-testid="reaction-error">
          {reactError}
        </p>
      )}
      {forwardOpen && forwardSource && (
        <ShareToConversationDialog
          open={forwardOpen}
          onClose={() => setForwardOpen(false)}
          source={forwardSource}
          commit={commitForward}
        />
      )}
      {senderCardOpen && personSender && <PersonCard person={personSender} onClose={() => setSenderCardOpen(false)} />}
    </>
  );
}

/**
 * A conversation entity chip that appears as soon as the referenced entity is
 * resolvable locally — no body-download / cloud-login round-trip. A local app
 * entity (e.g. a forwarded `flowpad_diagnosis`) already lives on disk, so its
 * chip shows immediately rather than as a blank message behind a Download button.
 *
 * Three-phase reception states (see useMessageAttachments.chipStateFor):
 *   installed — the entity resolves locally: today's solid chip (navigates).
 *   staged    — no local entity but a MessageAttachment row exists: dashed,
 *               clickable — opens the review/install modal (no navigation).
 *   hidden    — pre-download (`forceShow` false); the Download button carries it.
 */
/** A received `.flowmsg` file: clicking opens what IT carries for review, not the file itself. */
function FlowmsgFileChip({ attachment, projectId }: { attachment: MessageAttachment; projectId?: string | null }) {
  const { t } = useLingui();
  const review = useStagedMessageReview(projectId ?? null);
  return (
    <>
      <EntityChip
        entity={{
          typeId: new TypeId('file', String(attachment.asset_id ?? '')),
          type: 'file',
          id: String(attachment.asset_id ?? ''),
          name: attachment.name ?? 'file',
          icon: File,
        }}
        staged={!attachment.installed}
        onClick={() => void review.openFrom(attachment.openFlowmsg(), t`Could not open this message`)}
      />
      {review.dialog}
    </>
  );
}

/**
 * A staged/installed RAW FILE attachment (asset_type='file' — the OS-file-picker
 * lane). Unlike entity chips, a file never resolves to an entity: installed-ness
 * comes from the MA row's scope. Renders as a dashed File chip (staged) or solid
 * File chip (installed); clicking opens the review modal (install / uninstall +
 * content preview live there), matching the entity-chip flow.
 */
function MessageFileChip({
  attachment,
  localPath,
  projectId,
  siblingAttachments,
}: {
  attachment: MessageAttachment;
  /** Its bytes on this machine, when they are here. */
  localPath?: string | null;
  projectId?: string | null;
  siblingAttachments?: MessageAttachment[];
}) {
  const [reviewOpen, setReviewOpen] = useState(false);
  const typeId = new TypeId('file', String(attachment.asset_id ?? ''));
  // A value of a kind (`*.value.json`) is named by its kind, not shown as a bare file.
  const value = useFileLook(attachment.name, attachment.value_kind, localPath);
  return (
    <>
      <EntityChip
        entity={{
          typeId,
          type: 'file',
          id: String(attachment.asset_id ?? ''),
          name: value?.label ?? attachment.name ?? 'file',
          icon: value?.Icon ?? File,
        }}
        // What went wrong is read, never installed: it is not marked as waiting for that.
        staged={!contextFile(attachment.name) && !attachment.installed}
        onClick={() => setReviewOpen(true)}
      />
      {reviewOpen && (
        <AssetReviewDialog
          open={reviewOpen}
          onClose={() => setReviewOpen(false)}
          attachments={siblingAttachments?.length ? siblingAttachments : [attachment]}
          initialAttachmentId={attachment.id}
          attachmentProjectId={projectId ?? null}
        />
      )}
    </>
  );
}

/**
 * Ids of attached tasks that are the PARENT of another task attached to the
 * SAME message — their chips are suppressed.
 *
 * An assignment message carries the member's own task AND its group parent:
 * both must ride as real attachments (only attachments are packed into the body
 * bundle, so context-only sharing would strand the parent as an unresolvable
 * reference — see `useTaskAssignmentMessage`). But the message is a request to
 * do the CHILD's work; the parent is context, reachable via the child's
 * `parent_id` and the conversation's context row. So it ships, but doesn't
 * clutter the bubble.
 *
 * Only ever hides a parent whose child is attached here too — a task sent on
 * its own always renders. Resolution is async and self-correcting: until the
 * child's row is local (pre-download) nothing is hidden, and the parent chip
 * drops out once it resolves.
 */
function useAttachedParentTaskIds(entities: TypeId[]): Set<string> {
  const taskIds = useMemo(() => entities.filter((t) => t.type === Task.type).map((t) => String(t.id)), [entities]);
  const key = taskIds.join(',');
  const [parentIds, setParentIds] = useState<Set<string>>(new Set());

  useEffect(() => {
    // A lone task has no sibling to be the parent OF — nothing to hide.
    if (taskIds.length < 2) {
      setParentIds(new Set());
      return;
    }
    let cancelled = false;
    void Promise.all(
      taskIds.map((id) => dataManager.getByTypeId<Task>(new TypeId(Task.type, id)).catch(() => null)),
    ).then((tasks) => {
      if (cancelled) return;
      const attached = new Set(taskIds);
      const parents = new Set<string>();
      for (const t of tasks) {
        // Only suppress a parent that is itself attached to this message.
        if (t?.parent_id && attached.has(t.parent_id)) parents.add(t.parent_id);
      }
      setParentIds(parents);
    });
    return () => {
      cancelled = true;
    };
    // `key` is the stable identity of `taskIds` (order-preserving join).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  return parentIds;
}

/**
 * A project referenced by a message, on the generic entity chip. Not installed
 * on this machine: dashed, and clicking opens the review popup, whose project
 * branch offers Install project. Installed: the normal chip, like any installed
 * shared entity — Advanced reopens the popup (preview, greyed install, Open),
 * Standard / Vibe open the project. The popup is hoisted above the branch so installing from it (which
 * flips the chip) doesn't unmount it mid-install.
 */
function ProjectMessageChip({
  typeId,
  name,
  entityRow,
  entityUnavailable,
  conversationId,
  projectId,
}: {
  typeId: TypeId;
  name?: string | null;
  entityRow?: Project | null;
  entityUnavailable: boolean;
  conversationId: string;
  projectId?: string | null;
}) {
  const [reviewOpen, setReviewOpen] = useState(false);
  const { row, installed } = useLocalProject(typeId, entityRow);
  return (
    <span
      className="inline-flex items-center"
      data-testid="project-chip"
      data-state={installed ? 'installed' : 'staged'}
    >
      {installed ? (
        // Reopens the review popup (preview, greyed install, Open) in every view
        // mode. Other installed shared entities gate their popup to Advanced
        // because it carries Uninstall; a project's popup has none.
        <ContextEntityChip
          typeId={typeId}
          inside={{ type: 'conversation', id: conversationId }}
          onClick={() => setReviewOpen(true)}
        />
      ) : (
        <EntityChip
          entity={{ typeId, type: typeId.type, id: typeId.id, name: row?.name || name || t`Project` }}
          staged
          onClick={() => setReviewOpen(true)}
        />
      )}
      {reviewOpen && (
        <AssetReviewDialog
          open={reviewOpen}
          onClose={() => setReviewOpen(false)}
          attachments={[]}
          initialAttachmentId=""
          attachmentProjectId={projectId ?? null}
          project={{ typeId, name, entityRow, entityUnavailable }}
        />
      )}
    </span>
  );
}

/** The sender's own value file, drawn as the chip the receiver gets: named by its kind, opening the value. */
function LocalValueChip({ filename, localPath }: { filename: string; localPath: string }) {
  const { navigation } = useDockNavigation();
  const value = useFileLook(filename, useValueKind(contextFile(filename) ? null : localPath), localPath);
  return (
    <EntityChip
      entity={{ type: 'file', name: value?.label ?? filename, icon: value?.Icon ?? File }}
      title={filename}
      onClick={() => navigation.openDock(dockPointerForLocalFile(localPath))}
    />
  );
}

/** A file card for bytes on this machine: open opens it in the editor, reveal shows it in Finder/Explorer. */
function LocalAttachmentChip({
  localPath,
  ...chip
}: {
  url: string;
  filename: string;
  state?: AttachmentChipState;
  localPath: string | null;
}) {
  const { navigation } = useDockNavigation();
  return (
    <AttachmentChip
      {...chip}
      localPath={localPath}
      onOpenInEditor={localPath ? () => navigation.openDock(dockPointerForLocalFile(localPath)) : undefined}
      onRevealInFolder={
        localPath ? () => void openExternalFromComputeNode('@local', localPath, { select: true }) : undefined
      }
    />
  );
}

export function MessageEntityChip({
  typeId,
  conversationId,
  projectId,
  forceShow,
  attachment,
  siblingAttachments,
  carried,
}: {
  typeId: TypeId;
  conversationId: string;
  projectId?: string | null;
  forceShow: boolean;
  attachment?: MessageAttachment;
  siblingAttachments?: MessageAttachment[];
  /** The value riding this attachment's header (`prompt_preview`), when it carries one. */
  carried?: string | null;
}) {
  const { navigation } = useDockNavigation();
  const isAdvanced = useIsAdvanced();
  const { start: startSkillRun, picker: runPicker } = useRunSkillWithProjectPrompt();
  const [reviewOpen, setReviewOpen] = useState(false);
  const { run: openGitShare } = useOpenGitShare(attachment, projectId);
  const [openOutcome, setOpenOutcome] = useState<OpenShareOutcome | null>(null);

  // Installed here, the asset may answer to its own id (a webapp or a document is keyed on its path).
  const hereTypeId = (attachment?.installed && attachment.localTypeId) || typeId;
  // A hub-hosted repository has no row here to fetch (the request can only fail).
  const { data, notFound, isError } = useEntity<AnyEntity>(hereTypeId, { enabled: typeId.type !== 'git_repo' });
  // A project the message staged (its bundle carried it) is an ordinary
  // attachment chip below. A project reference with no staged attachment — an
  // invite sent before projects rode the bundle — keeps the project chip,
  // stated from the local row's mount path (KTD10).
  if (typeId.type === Project.type && !attachment) {
    return (
      <ProjectMessageChip
        typeId={typeId}
        entityRow={data as unknown as Project | null | undefined}
        entityUnavailable={notFound || isError}
        conversationId={conversationId}
        projectId={projectId}
      />
    );
  }
  // A hub-hosted repository has no row on any desktop: everything the chip shows rides the attachment.
  if (typeId.type === 'git_repo') return <GitRepoChip typeId={typeId} preview={carried} />;
  const state = chipStateFor(!!data, attachment, forceShow);
  if (state === 'hidden') return null;
  // Git-link chip: a git dependency folder shared through push-notify. The chip
  // carries only the repo origin (no bytes); clicking launches the
  // git-dependency wizard, which reuses+pulls an existing local checkout
  // (or clones once when none exists), registers it as a project, and
  // adds it as a dependency. After a completed run the staged
  // attachment is marked installed (metadata-only, no clone).
  const folderOrigin: GitOrigin | null =
    typeId.type === 'folder'
      ? ((attachment?.origin ??
          (data as unknown as { origin?: Record<string, unknown> } | null)?.origin ??
          null) as GitOrigin | null)
      : null;
  const handleFolderPull = folderOrigin
    ? async () => {
        const url = gitOriginCloneUrl(folderOrigin);
        if (!url) return;
        const targetProjectId = projectId ?? dataContext.project?.id ?? null;
        const result = await launchWizard('git-dependency', {
          title: t`Pull ${attachment?.name ?? 'git folder'}`,
          targetTypeId: typeId.toString(),
          payload: { projectId: targetProjectId, optional: false, mode: 'existing', url },
        });
        if (result.status === 'done' && attachment && !attachment.installed) {
          try {
            await attachment.install(targetProjectId ? 'project' : 'user', targetProjectId ?? undefined);
          } catch {
            // Install here only flips the chip state — the checkout succeeded
            // in the wizard, so a bookkeeping failure stays quiet.
          }
        }
      }
    : null;
  // Assigned-task chips install through the SAME review dialog as every other
  // staged entity — the dialog's Select-project / Install-in-project owns the
  // placement (project scope). No separate task project-picker: a staged task
  // chip falls through to `setReviewOpen(true)` below, so the click opens one
  // surface (the review dialog), never a picker-then-dialog pair. Git context
  // folders referenced by the task ride as their own folder chips (the
  // wizard-clone path above); loose attachment files ride as file attachments.
  // "Run icon near the skill": one-click install-if-needed + run in a Vibe
  // session (see useRunReceivedSkill). Only for skills with a staged/installed
  // attachment — not artifacts or plain shares.
  const runnable = !!attachment && TESTABLE_TYPES.has(typeId.type);
  // A shared credential whose value travelled too (secured transfer or a project vault) carries a lock.
  const valueLock =
    typeId.type === 'credential' ? (
      <CredentialValueLock typeId={typeId} name={attachment?.name} conversationId={conversationId} />
    ) : null;
  const runButton = runnable ? (
    <button
      type="button"
      title={t`Run skill`}
      data-testid="skill-run-icon"
      onClick={() => startSkillRun(attachment, projectId ?? null)}
      className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-primary/50 bg-background text-primary transition-colors hover:bg-primary/10"
    >
      <Play className="h-3 w-3" />
    </button>
  ) : null;
  // The dialog is hoisted ABOVE the staged/installed branch: installing from
  // the open modal flips the chip staged → installed, and the modal must stay
  // mounted mid-session so its header can flip to Uninstall (not vanish).
  const dialog = attachment && reviewOpen && (
    <AssetReviewDialog
      open={reviewOpen}
      onClose={() => {
        setReviewOpen(false);
        setOpenOutcome(null);
      }}
      attachments={siblingAttachments?.length ? siblingAttachments : [attachment]}
      initialAttachmentId={attachment.id}
      attachmentProjectId={projectId ?? null}
      initialOutcome={openOutcome}
    />
  );
  // A git share (or Git + copy) opens in one click, in the right project; a failure
  // or a question (which project? clone or copy?) opens the review.
  // A whole project is not a pointer: its review asks where it lands (Clone & Open, a taken name).
  const gitShare =
    (attachment?.transfer_mode === 'git' || attachment?.transfer_mode === 'both') &&
    attachment.asset_type !== 'project' &&
    !handleFolderPull;
  const onStagedClick =
    handleFolderPull ??
    (gitShare
      ? async () => {
          const out = await openGitShare();
          if (out.error || out.needs) {
            setOpenOutcome(out);
            setReviewOpen(true);
          }
        }
      : () => setReviewOpen(true));
  if (state === 'staged') {
    return (
      <>
        <span className="inline-flex min-w-0 max-w-full items-center gap-1">
          <EntityChip
            entity={{ typeId, type: typeId.type, id: typeId.id, name: attachment!.label ?? typeId.type }}
            staged
            title={gitShare ? t`Shared by Git — click to open the version that was shared` : undefined}
            onClick={() => void onStagedClick()}
          />
          {runButton}
          {valueLock}
        </span>
        {dialog}
        {runPicker}
      </>
    );
  }
  // Built on click, not in render: constructing an entity while rendering notifies the cache
  // (eslint-rules/no-entity-construct-in-render.js).
  const artifactData = typeId.type === Artifact.type && data ? data : null;
  // An artifact that stands for one local picture or video (a shared screen
  // recording) shows the media itself, like a raw media attachment does.
  const artifactFile = artifactData as { path?: string | null; asset_ref?: string } | null;
  const mediaPath = artifactFile?.path || artifactFile?.asset_ref || null;
  if (mediaPath && isLightboxMedia(mediaPath)) {
    return (
      <LocalAttachmentChip
        url={fsStore.getState().getServeUrl(LOCAL_COMPUTE_NODE, mediaPath)}
        filename={basename(mediaPath)}
        localPath={mediaPath}
      />
    );
  }
  // Installed via a MessageAttachment: behavior splits by view mode.
  //  • Advanced (or Dev): the chip KEEPS opening the review modal, where
  //    uninstall / test live and an "Open" button jumps to the entity view.
  //  • Standard / Vibe: no uninstall surface — the chip navigates straight to
  //    the entity view like any normal chip (onClick left undefined).
  // Chips without an attachment (plain shares, artifacts) keep their navigation
  // behavior — as do receive_policy='auto' row-only types (shared transcripts,
  // diagnoses): they auto-installed at unpack with nothing to review, so their
  // chip navigates straight to the entity.
  const autoInstalled = dataManager.getTypeInfo?.(typeId.type)?.receive_policy === 'auto';
  return (
    <>
      <span className="inline-flex min-w-0 max-w-full items-center gap-1">
        <ContextEntityChip
          typeId={hereTypeId}
          inside={{ type: 'conversation', id: conversationId }}
          onClick={
            artifactData
              ? () =>
                  void openArtifact(
                    artifactData instanceof Artifact
                      ? artifactData
                      : new Artifact(artifactData as unknown as Partial<Artifact>),
                    { navigation, currentProjectId: projectId ?? null },
                  )
              : handleFolderPull
                ? () => void handleFolderPull()
                : attachment && !autoInstalled && isAdvanced
                  ? () => setReviewOpen(true)
                  : undefined
          }
        />
        {runButton}
        {valueLock}
      </span>
      {dialog}
      {runPicker}
    </>
  );
}

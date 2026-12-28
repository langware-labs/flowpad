import { lifecyclesOf, onlyWithSessions, useHandledKeys } from './message-lifecycle';
import { continuesGroup } from './message-markdown';
import { useMessageSessions } from '@src/hooks/conversation/useMessageAutomationSessions';
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Trans } from '@lingui/react/macro';
import { GuestMessageLine } from './GuestMessageLine';
import { SteerLine } from './SteerLine';
import { HelpRequestBar } from '@src/components/help/help-request';
import { TicketClosedBar } from './TicketClosedBar';
import { useLingui } from '@lingui/react/macro';
import { LifeBuoy, RefreshCw } from 'lucide-react';
import {
  isHubHeld,
  ticketMessagesFromHub,
  Agent,
  agentWrote,
  AgenticProcess,
  Conversation,
  drivenMachineOf,
  isAgentMember,
  isDeploymentParticipant,
  fetchConversations,
  FlowMessage,
  MessageThread,
  pickupConversation,
  releaseTicket,
  settleTicket,
  QueryFilter,
  QueryRequest,
  TypeId,
  latestPointer,
  ChannelTransport,
  isSessionActive,
  isSessionTerminal,
  RemoteWorkerSession,
  SessionReplyPolicy,
  Task,
  toplog,
  dataContext,
  dataManager,
  computeNodeId,
  isRemoteControlAssistant,
  isRemoteControlKind,
  REMOTE_CONTROL_CHANNEL,
  RuntimeKind,
} from '@sdk';
import { ticketSenderId } from '@sdk/models/MessageSender';
import { sendReply } from '@sdk/entities/notifications';
import { RemoteControlBanner } from '@src/components/remote-control/RemoteControlBanner';
import {
  remoteControlQuestionsOf,
  type RemoteControlQuestion,
} from '@src/components/remote-control/RemoteControlOptions';
import { useRemoteControlOwnNode } from '@src/components/remote-control/RemoteControlPanel';
import { useRemoteAccess } from '@src/components/remote-control/useRemoteAccess';
import { useRemoteControlMachine } from '@src/components/remote-control/useRemoteControlMachine';
import { NODE_PARAM } from '@src/navigation/DockPointer';
import { useEntityBatch } from '@src/components/entity-batch/EntityBatchHydrator';
import { SealedNoteLine, SealedValuesPanel } from './SealedValuesPanel';

const HUB_ONLY_KINDS = new Set(['sealed_value', 'sealed_ack', 'sealed_pending', 'sealed_request']);
/** A message the feed draws as a line (or not at all), never as a bubble. */
const isLineKind = (kind: unknown) =>
  kind === FlowMessageKind.SESSION_EVENT ||
  kind === FlowMessageKind.TICKET_EVENT ||
  kind === FlowMessageKind.SEALED_NOTE ||
  HUB_ONLY_KINDS.has(String(kind));
import { claimTabSwitchReady, sinceTabSwitch } from '@src/navigation/tab-switch-state';
import { useAuth, useCloudStatus, useEntitiesQuery, useEntity, useOnTag, useProject } from '@sdk/react/hooks';
import type { FlowEvent } from '@sdk/tags/EventBus';
import type { ITask, TaskableMessage } from '@sdk/entities/task';
import { isClosedConversation, isHelpdeskKind, type ConversationParticipant } from '@sdk/entities/conversation';
import { conversationSenderId, conversationFacets, type TicketState } from './conversation-category';
import { TicketStatusControl } from './TicketStatusControl';
import {
  replyPickedUp,
  ticketActionClassName,
  ticketAffordances,
  ticketStatusSteps,
  type TicketVerb,
} from './ticket-affordances';
import { ThreadHeader } from './ThreadHeader';
import { ThreadStack } from './ThreadStack';
import { useAttentionPolling } from '@src/components/data-sources/useAttentionPolling';
import { syncConversationMessages } from '@src/components/stream-inbox-view/stream-inbox-api';
import {
  FlowMessageKind,
  helpRequestOf,
  markFlowMessagesReceived,
  diagnosisFoundIn,
  isDiagnosis,
} from '@sdk/entities/flow-message';
import { FlowpadDiagnosis } from '@sdk';
import { labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { FlowMessageBubble } from './FlowMessageBubble';
import { messageSummary } from './ChannelMessageExtras';
import { attachedEntities } from './useAttachments';
import { SessionEventLine } from './SessionEventLine';
import { SessionCard } from './SessionCard';
import { PromptRequestAnswerContext } from './attachment-actions';
import { AgentWorkLines } from './AgentWorkLines';
import { FileDropZone } from './file-drop';
import { LatestScroll } from './LatestScroll';
import { answeredMessageId, MessageComposer } from './MessageComposer';
import { ConversationActions, ConversationEndedLine } from './ConversationActions';
import { useImplementPlan } from './useImplementPlan';
import { useLocalUser } from './useLocalUser';
import { useMarkIssuesSeen } from './useMarkIssuesSeen';
import { PrivateMessageFrame } from './PrivateMessageFrame';
import { useMarkLatestRead } from './useMarkLatestRead';
import { useMembers } from '@src/hooks/use-members';
import {
  buildConversationItems,
  groupThreadItems,
  itemThreadId,
  partitionThreaded,
  flatThreadIdsOf,
  ConversationItemKind,
  anchorSessionItems,
  shouldShowSoloSendNotice,
  type ConversationItem,
} from './conversation-items';
import { indexCalls, runningProcessCalls } from './process-call';
import { itOperationOf } from './it-sends';
import { itMessageRequestOf } from '@src/components/assets/editor/agent-profile/it-message';
import { indexForms } from './message-form';
import { resolveAttachmentProjectId } from './conversation-context-aggregation';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { requestUiAction } from '@src/navigation/ui-actions';
import { useConversationMessageAttachments } from './useMessageAttachments';
import { DockPointer } from '@src/navigation/DockPointer';
import { useCurrentDock, useDockNavigation } from '@src/navigation/useDockNavigation';
import type { AppAction } from '@sdk/apps/conversation-app';
import { foldFeed, isFoldedRun, mayFold } from '@src/components/conversation-app/fold';
import { FoldedLine } from '@src/components/conversation-app/FoldedLine';
import { useConversationApp, type AppDrawer } from '@src/components/conversation-app/useConversationApp';
import { AssetExchangeLine } from '@src/components/asset-exchange/AssetExchangeLine';
import { useAssetExchange } from '@src/components/asset-exchange/use-asset-exchange';
import { useProcessesForTarget } from '@src/components/entity-execution-panel/hooks/useProcessesForTarget';
import { ConversationLiveActivity } from './ConversationLiveActivity';
import { mostRecentProcess } from '@src/utils/process-recency';
import { sessionRole, useConversationSessions, useLiveSessionNote } from '@src/hooks/useConversationSessions';
import { useMyEmail } from '@src/hooks/use-my-email';
import { taskIt, useMessageTasks } from './task-it';
import {
  conversationMessagesRequest,
  loadedPointers,
  olderConversationMessagesRequest,
  oldestCreatedDate,
} from './conversation-messages-query';
import { useApproveLiveSession } from '@src/components/collaboration/useApproveLiveSession';
import {
  failedPromptOf,
  lastAnsweredTurnOf,
  newestReplyOf,
  pendingPromptOf,
  promptTextOf,
  resultTextOf,
  sentRunSummaryOf,
  sessionEventOf,
} from './session-turns';
import { participantLabelByUserId } from './participant-display';
import { usePeople, writerOf } from '@src/components/contacts/person';
import { activityOf, ticketActorName, type TicketActivity } from './ticket-timeline';
import { isSessionExpired, sessionCardState } from './session-card-state';
import { LiveSessionActivity } from './LiveSessionActivity';
import { useRetryFailedPrompt } from './useRetryFailedPrompt';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import type { WorkerType } from './conversation-session-constants';
import { buildConversationStatusPrompt, buildMessageStartPrompt, withLiveSessionNote } from './prompt-building';
import { detachMessageFromSession, useConversationSession } from './useConversationSession';
import { applyProjectToConversation } from './apply-project-choice';
import type { ConversationProject } from './useConversationProject';
import { useIsMobile } from '@src/hooks/use-mobile';
import { PlaceBadge, placeBar, useOwnPlace, type Place } from '@src/components/phone-shell/PlaceBadge';
import { cn } from '@src/lib/utils';

interface ConversationViewProps {
  conversationId: string;
  /** Optional. Task-bound conversations (inbound .flowmsg) pass it; project-scoped do not. */
  task?: ITask | null;
  senderName?: string;
  /** The conversation's project questions (from `ConversationPanel`). Without it a session starts in
   *  the saved project, else the scratch folder, and Implement plan needs a task already filed. */
  project?: ConversationProject;
  /** Currently-selected message ids. Multiple entries when the selection
   *  came from clicking a context entity that's attached to more than one
   *  message — every one of those bubbles should light up together. */
  selectedMessageIds?: readonly string[];
  /** Called when the user clicks (or starts editing) a single message. The
   *  parent typically collapses the selection to just this bubble. */
  onSelectMessage?: (messageId: string) => void;
  /** Reports the most recent message id so the parent can default-select it. */
  onMostRecentMessageChange?: (messageId: string | null) => void;
  /** Open an executed message's run in the drawer's Runs tab, focused on it.
   *  Fired by the per-message run-status one-liner (not by executing). */
  onOpenRun?: (processId: string) => void;
  /** URL-carried thread filter: show only this thread's messages, unpacked.
   *  Null = every thread, each packed into one row. */
  threadId?: string | null;
  /** Open a thread (id) or return to the packed list (null). URL-first — the
   *  view never filters itself, it asks the host to navigate. */
  onThreadNavigate?: (threadId: string | null) => void;
  /** Restrict this view and every mutation to one Agent's formal stream inbox. */
  agentId?: string | null;
  /** Told which message the composer answers (null: the newest). Must be stable. */
  onAnsweringChange?: (messageId: string | null) => void;
  /** The place beside the chat where the conversation's app is drawn (`conversation-app/`), when the host has one. */
  appDrawer?: AppDrawer;
  /** Drawn as one side of a page that holds two conversations on one timeline (a help-desk ticket and its
   *  team conversation): the host places every feed item and owns where the controls and the composer go. */
  embed?: ConversationEmbed | null;
}

/** One side's feed, as its host needs it to lay both sides out by time. */
export interface EmbeddedFeed {
  /** `activity`: on a ticket, what the desk's side did at that moment (null for the requester's own items). */
  items: { key: string; sortAt: number; activity: TicketActivity | null }[];
  hasOlder: boolean;
  loadOlder: () => Promise<void>;
  /** The message window has landed (or failed): an empty `items` then means "no messages". */
  loaded: boolean;
  /** The conversation's initiator by name -- on a ticket, the person asking. */
  requester: string | null;
}

export interface ConversationEmbed {
  /** The grid placement of one feed item, by its key. */
  place: (key: string) => CSSProperties | undefined;
  /** This side's feed, reported whenever it changes. Must be stable. */
  onFeed: (feed: EmbeddedFeed) => void;
  /** Where this side's controls (a live-session banner, the conversation's own actions) are drawn; null hides them. */
  controlsSlot: HTMLElement | null;
  /** Where the ticket's toolbar (status, pick up, refresh) is drawn (the ticket page's Team header); null hides it. */
  toolbarSlot?: HTMLElement | null;
  /** The viewer owns the ticket's desk: they may close a ticket another staffer holds. */
  deskOwner?: boolean;
  /** A ticket's reply box waits for its state: what it says while not picked up / closed (it is disabled then). */
  locked?: { unpicked: string; closed: string };
  /** Where this side's composer, and the lines that belong with it, are drawn. */
  composerSlot: HTMLElement | null;
  placeholder?: string;
  /** Who this side's composer can tag, when it is more than the conversation's members. */
  mentionable?: ConversationParticipant[];
  /** A ticket's side: the desk's staff, in the ticket or not -- they name who acted on its team side. */
  staff?: ConversationParticipant[];
}

/** No drafts: one array, so a query with nothing to show hands the feed the same list every render. */
const NO_DRAFTS: FlowMessage[] = [];

export function ConversationView({
  conversationId,
  task,
  project,
  selectedMessageIds,
  onSelectMessage,
  onMostRecentMessageChange,
  onOpenRun,
  threadId,
  onThreadNavigate,
  agentId,
  onAnsweringChange,
  appDrawer,
  embed,
}: ConversationViewProps) {
  const { t } = useLingui();
  const conversationTypeId = useMemo(() => new TypeId(Conversation.type, conversationId), [conversationId]);
  const { data: conversation, refetch } = useEntity<Conversation>(conversationTypeId);
  const { localUser } = useLocalUser();
  const known = usePeople();

  // Resolve the conversation's headless run + its live status ONCE here, rather
  // than per bubble, and hand it to every executed message's run-status
  // one-liner. Load-bearing assumption: the backend reuses ONE run per
  // conversation (execute_prompt.py `_reuse_or_spawn_headless`), so the
  // most-recent run IS the run each executed message spawned. Same query key as
  // the Runs tab, so the two subscriptions dedup.
  const { processes: convRuns } = useProcessesForTarget(conversationTypeId.toString());
  const convRun = useMemo(() => mostRecentProcess(convRuns), [convRuns]);
  // The run entity carries live worker status now (headless turns broadcast
  // mid-turn), so read it directly instead of deriving over the stream.
  const convRunStatus = convRun?.workerStatus ?? null;

  // Every live session of this conversation, resolved ONCE and handed down:
  // the feed pins each to its opening message; each card reads its own row.
  const { byId: sessionsById, anchors: sessionAnchors } = useConversationSessions(conversationId);
  const { approve: approveSession, picker: approveSessionPicker } = useApproveLiveSession();
  const retryFailedPrompt = useRetryFailedPrompt();

  // Member roster used to resolve a message's hub-authoritative sender_id to
  // a display name. `useMembers` is the single precedence point: the live
  // entity-cache roster wins once populated (kept fresh by membership-change
  // fanout frames and list-refresh upserts), with the hook's one-shot hub
  // fetch as the initial-load source while the cache is cold.
  // `rosterReady` is true once the hub has answered for this conv at least
  // once (success or failure) — FlowMessageBubble uses it to gate the alert
  // glyph so legitimate load windows don't flash UNRESOLVED.
  const { members: memberRoster, ready: rosterReady, refresh: refreshMembers } = useMembers(conversationTypeId);
  const participants = memberRoster;

  const [agentScope, setAgentScope] = useState<Awaited<ReturnType<Agent['streamInboxScope']>> | null>(null);
  const refreshAgentScope = useCallback(async () => {
    if (!agentId) {
      setAgentScope(null);
      return;
    }
    try {
      const agent = await Agent.getById(agentId);
      if (!agent) throw new Error('agent not found');
      setAgentScope(await agent.streamInboxScope());
    } catch {
      setAgentScope({ agent_id: agentId, source_id: null, conversation_ids: [], thread_ids: [], flow_message_ids: [] });
    }
  }, [agentId]);
  useEffect(() => void refreshAgentScope(), [conversation?.message_ids, refreshAgentScope]);
  const allowedMessageIds = useMemo(
    () => (agentId ? new Set(agentScope?.flow_message_ids ?? []) : null),
    [agentId, agentScope?.flow_message_ids],
  );
  const storedPointers = useMemo(
    () =>
      (conversation?.conversationMessageIds ?? []).filter(
        (pointer) => !allowedMessageIds || allowedMessageIds.has(pointer.id),
      ),
    // conversationMessageIds is a parsed view over the message_ids JSON field.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [conversation?.message_ids, allowedMessageIds],
  );

  // The drafts this conversation shows in its feed: a live session's replies held for review (each its own
  // editable bubble) and private messages (messages only this person sees — PrivateMessageFrame). The
  // draft typed in the composer is NOT one of them — the composer holds it — so typing never touches this
  // query. Match is an explicit operator tree — the SDK's multi-key plain-object shorthand doesn't
  // recursively wrap operands, which makes real-time validate() crash.
  const draftsRequest = useMemo(
    () =>
      new QueryRequest({
        type: FlowMessage.type,
        scope: [],
        name: `drafts:${conversationId}`,
        query: new QueryFilter({
          match: {
            op: '$AND',
            operands: [
              { op: '$EQ', operands: ['conversation_id', conversationId] },
              { op: '$EQ', operands: ['delivery_status', 'draft'] },
              {
                op: '$OR',
                operands: [
                  { op: '$IS_NOT_NULL', operands: ['remote_worker_session_id'] },
                  { op: '$EQ', operands: ['draft_options.private', true] },
                ],
              },
            ],
          } as Record<string, unknown>,
        }),
      }),
    [conversationId],
  );
  const { data: draftMessages = NO_DRAFTS } = useEntitiesQuery<FlowMessage>(draftsRequest, {
    // Drafts are local rows: only a runtime that keeps a local store has any to show.
    enabled: !!conversationId && dataContext.caps.localFiles,
  });

  // All FlowMessages in this conversation, fetched in ONE live query (replaces
  // the per-bubble `useEntity` N+1). The query is the source of truth for
  // message bodies; the conversation's pointer list still drives order. Match
  // is wrapped in $AND for the same reason as the drafts query (the SDK's
  // plain-object shorthand doesn't recursively wrap operands). Capped at
  // CONVERSATION_MESSAGES_WINDOW newest rows so long-running conversations
  // don't fetch + watch O(total) entities on every open; older messages
  // load on demand via a `created_date $LT` cursor extension here.
  const messagesRequest = useMemo(() => conversationMessagesRequest(conversationId), [conversationId]);
  const {
    data: windowMessages = [],
    refetch: refetchConversationMessages,
    isSuccess: messagesLoaded,
    error: messagesError,
    hasMore: windowHasMore = false,
  } = useEntitiesQuery<FlowMessage>(messagesRequest, {
    enabled: !!conversationId,
  });
  // Older messages, a page at a time past the live window: `created_date` older than the oldest
  // loaded (a keyset). Kept per conversation; a new conversation starts from its window again.
  const [older, setOlder] = useState<{ conversationId: string; rows: FlowMessage[]; hasMore: boolean } | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const olderRows = older?.conversationId === conversationId ? older.rows : null;
  const hasOlder = olderRows ? !!older?.hasMore : windowHasMore;
  // On the hub page, help-desk staff read a ticket they are not in yet: the watched query answers only what
  // the role graph reaches (nothing, for them), so the ticket's own `messages` action is asked instead. Once
  // they are in it (a pickup, or a reply) the query answers and this is not used.
  const [staffRows, setStaffRows] = useState<{ conversationId: string; rows: FlowMessage[] } | null>(null);
  const feedLoaded = messagesLoaded || !!messagesError;
  const staffRead = isHelpdeskKind(conversation?.kind) && feedLoaded && windowMessages.length === 0;
  const ticketStamp = conversation?.updated_date ? String(conversation.updated_date) : '';
  useEffect(() => {
    if (!staffRead) return;
    let current = true;
    void ticketMessagesFromHub(conversationId)
      .then(
        (rows) => current && rows && setStaffRows({ conversationId, rows: rows.map((row) => new FlowMessage(row)) }),
      )
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [staffRead, conversationId, ticketStamp]);
  const conversationMessages = useMemo(() => {
    const extra = [
      ...(olderRows ?? []),
      ...(staffRead && staffRows?.conversationId === conversationId ? staffRows.rows : []),
    ];
    if (!extra.length) return windowMessages;
    const held = new Set(windowMessages.map((m) => m.id));
    return [...windowMessages, ...extra.filter((m) => !held.has(m.id))];
  }, [windowMessages, olderRows, staffRead, staffRows, conversationId]);
  const loadOlder = useCallback(async () => {
    const before = oldestCreatedDate(conversationMessages);
    if (!conversationId || !before || loadingOlder) return;
    setLoadingOlder(true);
    try {
      const rows = await dataManager.query<FlowMessage>(olderConversationMessagesRequest(conversationId, before), true);
      const more = (rows as unknown as { has_more?: boolean }).has_more ?? false;
      setOlder((prev) => ({
        conversationId,
        rows: [...(prev?.conversationId === conversationId ? prev.rows : []), ...rows],
        hasMore: more,
      }));
    } finally {
      setLoadingOlder(false);
    }
  }, [conversationId, conversationMessages, loadingOlder]);
  // The order of the messages: the conversation's pointer log (``message_ids``) where it keeps
  // one; a conversation without one (the hub keeps no such log) is ordered by the messages
  // themselves — otherwise it read "No messages yet".
  // A conversation WITH a log is ordered by it even when the agent scope leaves none of it (scope
  // pending, empty or failed): falling back to the loaded messages then drew — and acked — rows
  // outside the scope. The fallback is held to the same scope.
  const hasPointerLog = (conversation?.conversationMessageIds?.length ?? 0) > 0;
  const pointers = useMemo(
    () =>
      hasPointerLog
        ? storedPointers
        : conversationMessages
            .filter((m) => !allowedMessageIds || allowedMessageIds.has(m.id))
            .map((m) => ({ id: m.id, type: FlowMessage.type, ts: String(m.created_date ?? '') }))
            .sort((a, b) => {
              // An undated message sorts last; equal times keep a stable order by id.
              const ta = Date.parse(a.ts);
              const tb = Date.parse(b.ts);
              const ka = Number.isNaN(ta) ? Infinity : ta;
              const kb = Number.isNaN(tb) ? Infinity : tb;
              return ka === kb ? a.id.localeCompare(b.id) : ka - kb;
            }),
    [conversationMessages, storedPointers, hasPointerLog, allowedMessageIds],
  );
  // `tab_switch` ready point for a conversation tab: the first frame after its
  // message window arrived (or failed). Once per mounted conversation.
  const readyTracedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!conversationId || readyTracedRef.current === conversationId) return;
    if (messagesError) {
      readyTracedRef.current = conversationId;
      toplog.log(
        'tab_switch',
        `error ${sinceTabSwitch()} sink=conversation_messages conversation=${conversationId.slice(0, 8)} err:`,
        messagesError,
      );
      return;
    }
    if (!messagesLoaded) return;
    readyTracedRef.current = conversationId;
    if (!toplog.isOn('tab_switch')) return;
    const count = conversationMessages.length;
    requestAnimationFrame(() => {
      if (!claimTabSwitchReady()) return;
      toplog.log(
        'tab_switch',
        `ready ${sinceTabSwitch()} kind=conversation mode=cold conversation=${conversationId.slice(0, 8)} messages=${count}`,
      );
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- logs a count, not a dependency
  }, [conversationId, messagesLoaded, messagesError]);
  const conversationMessagesKey = conversationMessages
    .map((message) => message.id)
    .sort()
    .join(',');
  useEffect(() => {
    if (!agentId || !conversationMessagesKey) return;
    // Source projection writes the FlowMessage and the conversation pointer in
    // one backend pass, but their live-query frames are independent. A new raw
    // message is therefore the reliable prompt to pull both the pointer list
    // and the Agent's formal source scope before rendering it.
    void Promise.all([refetch(), refreshAgentScope()]).catch(() => {
      // Keep the already-rendered thread during a transient refresh failure.
    });
  }, [agentId, conversationMessagesKey, refetch, refreshAgentScope]);
  const messagesById = useMemo(() => {
    const entries: Array<[string, FlowMessage]> = [];
    for (const message of conversationMessages) {
      if (message.id && (!allowedMessageIds || allowedMessageIds.has(message.id))) entries.push([message.id, message]);
    }
    return new Map(entries);
  }, [allowedMessageIds, conversationMessages]);
  // The agent this conversation is with: the one that writes or works here, when no other person is in it.
  const agentName = useMemo(() => {
    // The hub's roster has the agent itself (`identity`); a desktop's conversation the deployment it runs as.
    const agents = memberRoster.filter(isAgentMember);
    if (!agents.length) agents.push(...(conversation?.members ?? []).filter(isDeploymentParticipant));
    if (memberRoster.filter((member) => !isAgentMember(member)).length > 1 || agents.length > 1) return null;
    if (agents[0]?.name) return agents[0].name;
    const last = [...conversationMessages].reverse().find((message) => message.handling_by || agentWrote(message));
    return last?.handling_by || last?.sender_name?.trim() || null;
  }, [conversation?.members, conversationMessages, memberRoster]);

  // Pull this conversation's hub messages once per open (and whenever the
  // pointer set changes — a new reply landed). The backend syncs only the
  // new/changed messages in a single request (LWW by updated_date); the live
  // `messagesById` query above renders whatever lands, so no per-message
  // backfill loop or remount-keying is needed.
  useEffect(() => {
    // The hub page reads the hub itself; there is no local copy to pull into.
    if (!conversationId || isHubOnly()) return;
    void syncConversationMessages(conversationId, agentId ?? undefined).catch(() => {
      // Hub offline / not configured — the local query still renders what we
      // already have; avoid surfacing transient sync failures to the user.
    });
    // Re-sync when the pointer set changes so brand-new replies pull through.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentId, conversationId, pointers.map((p) => p.id).join(',')]);

  // Implement Plan lifecycle — spawn + watch + open. See `useImplementPlan.ts`
  // for the full lifecycle docs. The hook returns `runImplementPlan` to wire
  // into each bubble's chip and a single `openPlanSession` that flips every
  // spec-bearing bubble to the "Open Plan Implementation Session" link the
  // instant any session in the thread exists (live or in-flight).
  // A message's ⋮ menu starts a worker on THAT message — the header's launch
  // lifecycle, one instance for the whole feed, with a message-pinned prompt.
  // A worker opened here is told when the user has a live session open on the other machine.
  const liveSessionNote = useLiveSessionNote(conversationId, useAuth().cloudUser?.id);
  const buildStatusPrompt = useCallback(
    () => withLiveSessionNote(buildConversationStatusPrompt(conversationTypeId), liveSessionNote),
    [conversationTypeId, liveSessionNote],
  );
  const { launch: launchWorker, conversationProcess } = useConversationSession({
    conversation: conversation ?? null,
    project,
    buildPrompt: buildStatusPrompt,
  });
  // Launching a worker is desktop work: on a phone no message (bubble or its menu) offers it.
  const mobile = useIsMobile();
  // A machine's Remote control conversation. Seen from another device (the hub page on a phone) it carries the
  // strip that says open / locked and unlocks; at the machine itself the top bar says it, and there is no strip.
  const isRemoteControl = isRemoteControlKind(conversation?.kind) || conversation?.channel === REMOTE_CONTROL_CHANNEL;
  const ownNode = useRemoteControlOwnNode();
  const currentDock = useCurrentDock();
  const dockNode = currentDock?.options?.[NODE_PARAM] ?? null;
  const namedNode = isRemoteControl ? dockNode : null;
  // Opened from the Stream Inbox the conversation names no machine: on the hub page it is looked up among the person's own.
  const lookedUpNode = useRemoteControlMachine(
    isRemoteControl && !namedNode && !dataContext.caps.localFiles ? conversationId : null,
  );
  const remoteNode = namedNode ?? lookedUpNode;
  const drivenNode =
    remoteNode && `compute_node-${computeNodeId(remoteNode)}` !== ownNode ? computeNodeId(remoteNode) : null;
  const remoteAccess = useRemoteAccess(drivenNode);
  const remoteLocked = !!drivenNode && remoteAccess.view.state !== 'open' && remoteAccess.view.state !== 'loading';
  const drivenMachine = drivenMachineOf(conversation) || t`your machine`;
  const ownPlace = useOwnPlace();
  const remoteNotApproved = ['not_approved', 'pending', 'off'].includes(remoteAccess.view.state);
  // An option button answers the question the way typing it would: the option, as the owner's next message.
  const answerRemoteControlQuestion = useCallback(
    (option: string) => {
      void sendReply({ conversationId }, option)
        .then(() => refetch())
        .catch((error) => console.error('[ConversationView] answer failed', error));
    },
    [conversationId, refetch],
  );
  const launchWorkerOnMessage = useCallback(
    (messageId: string, worker: WorkerType) =>
      launchWorker(
        worker,
        () =>
          withLiveSessionNote(
            buildMessageStartPrompt(conversationTypeId, new TypeId(FlowMessage.type, messageId)),
            liveSessionNote,
          ),
        messageId,
      ),
    [launchWorker, conversationTypeId, liveSessionNote],
  );

  const { runImplementPlan, openPlanSession } = useImplementPlan({
    task,
    conversationId,
    conversation,
    pointers,
    project,
  });

  // View Plan opens the spec's `.md` in the Milkdown dock — read-write,
  // same target the Shared Context "View" spec row navigates to.
  // `MessageBubble` does the spec-TypeId lookup per bubble and invokes this
  // with the spec id.
  const { navigation: dockNavigation } = useDockNavigation();
  const runViewPlan = useCallback(
    (specId: string) => {
      dockNavigation.openDock(DockPointer.forSpec(specId));
    },
    [dockNavigation],
  );

  // Bubbles for the loaded messages only: an older pointer waits for "load older" instead of
  // fetching its message on its own.
  const shownPointers = useMemo(
    () => (messagesLoaded ? loadedPointers(pointers, new Set(messagesById.keys())) : pointers),
    [messagesLoaded, pointers, messagesById],
  );
  const orderedItems = useMemo(
    () => buildConversationItems(shownPointers, draftMessages),
    [shownPointers, draftMessages],
  );

  // What this conversation's channel is — the backend's `channel_spec`. A reply goes out
  // through a data source only when the channel's transport says so; Flowpad's own chat is
  // a channel too, not the absence of one. A hub runtime carries no spec: its rows are the
  // hub's own conversations, which never reply through a local source.
  const channelSpec = conversation?.channel_spec ?? null;
  const channel = channelSpec?.transport === ChannelTransport.Source ? channelSpec.name : undefined;
  // The message the composer answers — local composer state, not navigation (nothing is shown
  // differently; the next send quotes it).
  const [replyTo, setReplyTo] = useState<FlowMessage | null>(null);
  useEffect(() => setReplyTo(null), [conversationId, threadId]);
  // What the channel lets a person do to one message — read off its spec. Reply is the `replies`
  // trait (Flowpad's own chat included); a native message is answered by its hub id, a channel's
  // by its origin.
  const channelTraits = channelSpec
    ? {
        quotes: !!channelSpec.quotes,
        reacts: !!channelSpec.reacts,
        answersInvites: !!channelSpec.answers_invites,
        native: channelSpec.transport === ChannelTransport.Flowpad,
        addressKind: channelSpec.address_kind,
      }
    : null;
  // Each message come in on the channel: where it is on its way to an answer (live statuses + the feed's answers).
  // A channel nobody else answers (the person's own — their Tasks channel) has no such way: no line.
  const answered = !!channel && conversation?.channel_answered !== false;
  const handledKeys = useHandledKeys(answered ? conversation?.channel_source_id : null);
  // The sessions automations started on this conversation's messages (one live query): the chip on each
  // message, and the lifecycle line's handling / didn't-finish states.
  const {
    automation: automationSessions,
    manual: manualSessions,
    automate: automateSessions,
  } = useMessageSessions(conversationId);
  // X on a message's session chip. Removing the conversation's last session un-files it from its project: the
  // next launch picks one again. A conversation from a remote project keeps it — its mapping would file it there again.
  const detachSession = useCallback(
    (session: AgenticProcess, messageId: string) => {
      void detachMessageFromSession(session, messageId).then((detached) => {
        if (!detached || !conversationId || conversation?.remote_project_id) return;
        if (conversationProcess || automationSessions.size > 0) return;
        if ([...manualSessions.keys()].some((id) => id !== messageId)) return;
        applyProjectToConversation(conversationId, null).catch((err) => {
          console.error('[ConversationView] clear project after last session failed', err);
        });
      });
    },
    [conversationId, conversation?.remote_project_id, conversationProcess, automationSessions, manualSessions],
  );
  const lifecycles = useMemo(() => {
    // A channel nobody here answers still shows the way of a message an automation's agent took.
    if (!answered && automationSessions.size === 0) return null;
    const ordered = orderedItems.flatMap((it): FlowMessage[] => {
      const fm = it.kind === ConversationItemKind.POINTER ? messagesById.get(it.messageId) : undefined;
      return fm ? [fm] : [];
    });
    const all = lifecyclesOf(ordered, handledKeys, automationSessions);
    return answered ? all : onlyWithSessions(all, automationSessions);
  }, [answered, orderedItems, messagesById, handledKeys, automationSessions]);
  /** A message in one line, its writer named as everywhere else. */
  const summaryOf = (fm: FlowMessage) => {
    const summary = messageSummary(fm, t`Someone`);
    return { ...summary, sender: writerOf(known, fm, conversation).knownAs || summary.sender };
  };
  const quotedFor = (fm: FlowMessage | null) => {
    if (!fm?.reply_to_id) return null;
    const parent = messagesById.get(fm.reply_to_id);
    if (!parent) {
      // Outside the loaded window (or not here yet): still say it is a reply, and open the
      // conversation on that message — a navigation, so the loader resolves it.
      const parentId = fm.reply_to_id;
      return {
        sender: t`Earlier message`,
        text: t`Open the message this replies to`,
        onJump: () =>
          dockNavigation.openDock(
            DockPointer.forConversation(conversationId, { messageId: parentId, agentId: agentId ?? null }),
          ),
      };
    }
    const jump = () =>
      document
        .querySelector(`[data-testid="message-bubble-${parent.id}"]`)
        ?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    return { ...summaryOf(parent), onJump: jump };
  };

  // Attention-driven polling: while this source-backed conversation is the
  // SELECTED dock, keep its DataSource due (request_poll on an interval) so
  // new messages land fast; deselect and the requests stop on their own.
  const attentionSourceId = agentId
    ? (agentScope?.source_id ?? undefined)
    : (conversation?.channel_source_id ?? undefined);
  useAttentionPolling(attentionSourceId, conversationId);

  // The ingest sync boundary is too early: stream inbox projection runs as a detached
  // subscriber and writes the FlowMessage + conversation pointer afterward.
  // Refresh on the existing post-projection event instead, scoped to this
  // Agent's DataSource so another active source cannot disturb this thread.
  useOnTag(
    'stream_inbox.*.message.projected',
    () => {
      if (!agentId || !attentionSourceId) return;
      void Promise.all([refetch(), refetchConversationMessages(), refreshAgentScope()]).catch(() => {
        // Keep the already-rendered thread during a transient refresh failure.
      });
    },
    {
      scope: [attentionSourceId ? `data_source:${attentionSourceId}` : 'data_source:__inactive__'],
    },
  );

  // What is in flight. Local state, because the line must appear the instant
  // the user hits Send — the worker's process does not exist yet. Cleared when
  // the reply lands, which is the only honest signal it is no longer sending.
  const [sendingText, setSendingText] = useState<string | null>(null);
  // A channel reply that did not go: the send runs after its request returned, so the channel's refusal arrives
  // as a live signal (`stream_inbox.<provider>.reply.failed`) and replaces the "Sending" line, with its words.
  const [notSent, setNotSent] = useState<{ text: string; reason: string } | null>(null);
  useOnTag(
    'stream_inbox.*.reply.failed',
    (event: FlowEvent) => {
      const data = (event.data ?? {}) as { conversation_id?: string; reason?: string };
      if (data.conversation_id !== conversationId) return;
      setNotSent({ text: sendingText ?? '', reason: String(data.reason ?? '') });
      setSendingText(null);
    },
    { target: `conversation:${conversationId}` },
  );

  useEffect(() => {
    if (sendingText) setSendingText(null);
    // Intentionally keyed on the pointer count alone: a new message in this
    // conversation IS the arrival, whichever direction it came from.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pointers.length]);

  // Authoritative per-thread sizes. The feed query is windowed, so counting
  // the loaded messages would undercount a long thread; MessageThread carries
  // the real number and this is the only reason the entity is fetched here.
  const threadsRequest = useMemo(
    () =>
      new QueryRequest({
        type: MessageThread.type,
        name: `threads:${conversationId}`,
        query: new QueryFilter({
          match: { op: '$EQ', operands: ['conversation_id', conversationId] },
        }),
      }),
    [conversationId],
  );
  // The packed view reads the counts; a thread-filtered view reads its own row for the header.
  const { data: threads = [] } = useEntitiesQuery<MessageThread>(threadsRequest, {
    enabled: !!conversationId,
  });
  const currentThread = threadId ? (threads.find((th) => th.id === threadId) ?? null) : null;
  const threadCounts = useMemo(
    () =>
      new Map(
        threads
          .filter((th) => !agentId || agentScope?.thread_ids.includes(th.id ?? ''))
          .map((th) => [th.id ?? '', th.message_count ?? 0]),
      ),
    [agentId, agentScope?.thread_ids, threads],
  );
  const flatThreadIds = useMemo(() => flatThreadIdsOf(threads), [threads]);

  // Two views of one feed, chosen by the URL:
  //   ?thread=<id> → only that thread's messages, unpacked
  //   (absent)     → every thread packed into one row, internal chat flat
  //
  // Threaded and session messages are disjoint — an ingested email never has a
  // `remote_worker_session_id` — so each grouper gets its own slice. Session
  // messages collapse onto the message that opened the session (the anchor);
  // follow-ups, replies and lifecycle lines are hidden from the thread and
  // live in the session view.
  // A prompt call's answer is a message of its own on the wire, but it reads as the call's status:
  // it renders on the call's card, never as a bubble.
  const calls = useMemo(() => indexCalls(messagesById.values()), [messagesById]);
  const itOperation = useMemo(() => itOperationOf([...messagesById.values()]), [messagesById]);
  const itAgentId = itOperation?.agentId ?? null;
  // The operation's conversation sends the operation again, to every machine of its agent.
  const sendItAgain = useMemo(() => {
    if (!itAgentId) return null;
    const agent = new Agent({ id: itAgentId });
    return async (text: string, files: File[]) => {
      await agent.itMessage({ ...(await itMessageRequestOf(text, files)), conversation_id: conversationId });
    };
  }, [itAgentId, conversationId]);
  const composerPlaceholder = (() => {
    if (itOperation) {
      if (itOperation.machines === 1) return t`Send to 1 machine`;
      return itOperation.machines > 1 ? t`Send to ${itOperation.machines} machines` : t`Send to the machines`;
    }
    if (channelSpec && !channelSpec.home) return t`Reply in ${channelSpec.title}`;
    return mobile && agentName ? t`Message ${agentName}` : undefined;
  })();
  // Calls running on this machine, asked once per conversation — and only while a call is still
  // unanswered — so a card mounting mid-run says "working…".
  const [runningCalls, setRunningCalls] = useState<ReadonlySet<string>>(() => new Set());
  const askRunning = calls.unanswered;
  useEffect(() => {
    if (!askRunning) return;
    let live = true;
    void runningProcessCalls(conversationId)
      .then((ids) => live && setRunningCalls(new Set(ids)))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [conversationId, askRunning]);
  const forms = useMemo(() => indexForms(messagesById.values()), [messagesById]);
  const messageFormFor = (id: string) => {
    const form = forms.formByMessage.get(id);
    return form ? { form, answers: forms.answersByForm.get(form.form_id) ?? [] } : null;
  };
  const formAnswersFor = (id: string) => {
    const entry = forms.answersByMessage.get(id);
    if (!entry) return null;
    const all = forms.answersByForm.get(entry.answers.form_id) ?? [];
    return { entry, form: forms.formById.get(entry.answers.form_id) ?? null, latest: all.at(-1) === entry };
  };
  const promptCallFor = (id: string) => {
    const call = calls.callByMessage.get(id);
    if (!call) return null;
    return { call, answer: calls.answerByCall.get(call.call_id) ?? null, running: runningCalls.has(call.call_id) };
  };
  /** The message a help request is, which a worker is started on: the request, else its diagnosis. */
  const helpRequestId = useMemo(() => {
    const feed = orderedItems.flatMap((it) => (it.kind === ConversationItemKind.POINTER ? (messagesById.get(it.messageId) ?? []) : []));
    return helpRequestOf(feed)?.id ?? null;
  }, [orderedItems, messagesById]);
  // Whether, not which: the ticket page hands a new embed on every feed it is told, and items rebuilt for
  // it would tell it a new feed again -- a loop that starved every tab switch.
  const embedded = !!embed;
  // An asset's line stands right after the message that brought it, and speaks for every later one about it.
  const { lines: assetLines, drawnByLine } = useAssetExchange(conversationId);
  const linesAt = useMemo(() => {
    const at = new Map<string, typeof assetLines>();
    for (const line of assetLines) at.set(line.message_id, [...(at.get(line.message_id) ?? []), line]);
    return at;
  }, [assetLines]);
  const groupedItems = useMemo(() => {
    const getFm = (id: string) => messagesById.get(id) ?? null;
    const drawnElsewhere = (id: string) => calls.answerMessageIds.has(id) || (drawnByLine(getFm(id)) && !linesAt.has(id));
    const feed = orderedItems.filter((it) => !(it.kind === ConversationItemKind.POINTER && drawnElsewhere(it.messageId)));
    // A help-desk ticket is one thread: its messages are never folded into threads of their own.
    if (isHelpdeskKind(conversation?.kind)) return anchorSessionItems(feed, getFm, sessionAnchors);
    if (threadId) {
      const inThread = feed.filter((it) => itemThreadId(it, getFm) === threadId);
      return anchorSessionItems(inThread, getFm, sessionAnchors);
    }
    // A ticket reads top to bottom: a reply must not fold the customer's request into a thread row.
    if (embedded) return anchorSessionItems(feed, getFm, sessionAnchors);
    const { threaded, plain } = partitionThreaded(feed, getFm, flatThreadIds);
    return [
      ...groupThreadItems(threaded, getFm, threadCounts),
      ...anchorSessionItems(plain, getFm, sessionAnchors),
    ].sort((a, b) => a.sortAt - b.sortAt);
  }, [
    orderedItems,
    messagesById,
    threadId,
    threadCounts,
    flatThreadIds,
    sessionAnchors,
    calls,
    embedded,
    conversation?.kind,
    drawnByLine,
    linesAt,
  ]);

  // What the diagnosis found, when it came as a message of its own: the request above it says so (`withDiagnosisFound`).
  const diagnosisFound = useMemo(() => diagnosisFoundIn(messagesById.values()), [messagesById]);
  const diagnosisName = labelForType(FlowpadDiagnosis.type);

  // A message right under one from the same sender, moments later, drops its avatar and name.
  const continuations = useMemo(() => {
    const keys = new Set<string>();
    let prev: { sender_id?: string | null; at: number } | null = null;
    for (const item of groupedItems) {
      const fm = item.kind === ConversationItemKind.POINTER ? messagesById.get(item.messageId) : null;
      if (
        item.kind !== ConversationItemKind.POINTER ||
        !fm ||
        fm.kind === FlowMessageKind.SESSION_EVENT ||
        fm.kind === FlowMessageKind.SEALED_NOTE ||
        // A steer or a guest message is its own card, so the bubble under it starts a group: it shows who is speaking.
        fm.kind === FlowMessageKind.STEER ||
        fm.kind === FlowMessageKind.GUEST_MESSAGE ||
        // The machine wrote a diagnosis, under the person's id: it shows its own sender, and so does what follows.
        isDiagnosis(fm) ||
        drawnByLine(fm)
      ) {
        prev = null;
        continue;
      }
      // IT replies are all written by the agent; each machine is its own sender. In a Remote control
      // conversation the assistant's lines may carry the owner's id, so the side is part of who speaks.
      const speaker = isRemoteControl && isRemoteControlAssistant(fm) ? 'remote-control-assistant' : fm.sender_id;
      const cur = { sender_id: fm.it_reply?.node_typeid ?? speaker, at: Date.parse(item.timestamp) };
      if (continuesGroup(prev, cur)) keys.add(item.key);
      prev = linesAt.has(item.messageId) ? null : cur;
    }
    return keys;
  }, [groupedItems, messagesById, isRemoteControl, drawnByLine, linesAt]);

  // The assistant's questions in a Remote control conversation: each one's options, and the one the owner
  // answered with — the owner's next line, when it is one of them.
  const remoteControlQuestions = useMemo(() => {
    if (!isRemoteControl) return new Map<string, RemoteControlQuestion>();
    return remoteControlQuestionsOf(
      groupedItems.flatMap((item) => {
        const fm = item.kind === ConversationItemKind.POINTER ? messagesById.get(item.messageId) : null;
        return item.kind === ConversationItemKind.POINTER && fm ? [{ ...fm, id: item.messageId }] : [];
      }),
    );
  }, [groupedItems, messagesById, isRemoteControl]);

  // The feed's last message bubble keeps its Reply / Forward row; earlier ones show theirs on hover.
  const latestBubbleKey = useMemo(() => {
    for (let i = groupedItems.length - 1; i >= 0; i--) {
      const item = groupedItems[i];
      const row =
        item.kind === ConversationItemKind.THREAD_GROUP
          ? item.head
          : item.kind === ConversationItemKind.SESSION_ANCHOR
            ? item.anchor
            : item;
      if (row.kind !== ConversationItemKind.POINTER) continue;
      if (!isLineKind(messagesById.get(row.messageId)?.kind)) return row.key;
    }
    return null;
  }, [groupedItems, messagesById]);

  // Each live session's messages, in feed order: its card offers Retry on a failed prompt
  // (nothing answered it since) and names the prompt the host is working on.
  const messagesBySession = useMemo(() => {
    const bySession = new Map<string, FlowMessage[]>();
    for (const item of orderedItems) {
      const fm = item.kind === ConversationItemKind.POINTER ? messagesById.get(item.messageId) : item.draft;
      const sid = fm?.remote_worker_session_id;
      if (!fm || !sid) continue;
      const fms = bySession.get(sid);
      if (fms) fms.push(fm);
      else bySession.set(sid, [fm]);
    }
    return bySession;
  }, [orderedItems, messagesById]);
  const turnsBySession = useMemo(
    () =>
      new Map(
        [...messagesBySession].map(([sid, fms]) => [
          sid,
          {
            failed: failedPromptOf(fms),
            pending: pendingPromptOf(fms),
            lastAnswered: lastAnsweredTurnOf(fms),
            reply: newestReplyOf(fms),
            runSummary: sentRunSummaryOf(fms),
            prompt: fms.map(promptTextOf).find((text) => text.trim()) ?? null,
          },
        ]),
      ),
    [messagesBySession],
  );

  // Where the composer of an open thread writes: a native thread joins its root; a channel whose
  // replies only thread (email, Slack) answers the thread's newest message; a quoting channel's
  // thread is the chat itself, so a plain send already lands in it.
  const threadTarget = useMemo(() => {
    if (!threadId) return null;
    const title = currentThread?.title ?? '';
    if (!channel) return { title, rootId: currentThread?.thread_key || null };
    if (channelSpec?.quotes) return { title };
    const getFm = (id: string) => messagesById.get(id) ?? null;
    const newest = [...orderedItems]
      .reverse()
      .find((it) => it.kind === ConversationItemKind.POINTER && itemThreadId(it, getFm) === threadId);
    return { title, answerId: newest?.kind === ConversationItemKind.POINTER ? newest.messageId : null };
  }, [threadId, currentThread, channel, channelSpec?.quotes, orderedItems, messagesById]);
  const answeringId = answeredMessageId(replyTo, threadTarget);
  useEffect(() => onAnsweringChange?.(answeringId), [answeringId, onAnsweringChange]);

  // One row of the feed — a normal bubble or a draft bubble. A stray
  // kind=session_event row (a lifecycle line whose session the feed could not
  // anchor) renders as a slim centered system line.
  /** ``threadTask``: the task a collapsed thread is about — shown on the message the stack shows (its newest),
   *  so a task's thread offers its chips without expanding it. */
  const lastTicketEventId = useMemo(() => {
    for (let i = orderedItems.length - 1; i >= 0; i--) {
      const it = orderedItems[i];
      if (
        it.kind === ConversationItemKind.POINTER &&
        messagesById.get(it.messageId)?.kind === FlowMessageKind.TICKET_EVENT
      )
        return it.messageId;
    }
    return null;
  }, [orderedItems, messagesById]);
  // A ticket names no staffer on its side: a line a staffer wrote names them as the desk (the hub masks the copy it
  // relays; this masks the one written here before the hub had answered).
  const asTheRequesterReadsIt = (fm: FlowMessage): string => {
    const text = fm.text ?? '';
    if (!isHelpdeskConversation || !deskName || !fm.sender_id || ticketSenderId(fm) === conversation?.initiated_by)
      return text;
    const names = [
      participantLabelByUserId(participants, fm.sender_id),
      selfIds.includes(fm.sender_id) ? localUser?.name?.trim() : null,
      fm.sender_name?.trim(),
    ].filter((n): n is string => !!n && n !== deskName);
    return names.reduce((said, name) => said.split(name).join(deskName), text);
  };
  const renderConversationItem = (item: ConversationItem, threadTask: Task | null = null, continuation = false) => {
    if (item.kind === ConversationItemKind.POINTER) {
      const id = item.messageId;
      const fm = messagesById.get(id) ?? null;
      // The pointer list lands before the message window: until the window
      // arrives every bubble would fetch itself and flash "Loading message…".
      if (!fm && !messagesLoaded && !messagesError) return null;
      if (fm?.kind === FlowMessageKind.SESSION_EVENT) {
        return <SessionEventLine key={item.key} text={asTheRequesterReadsIt(fm)} />;
      }
      // An act on a ticket (picked up, returned, closed, reopened, solved): a line, not a bubble. The person who asked can reopen from the line
      // that says it is closed (they have no ticket controls of their own).
      if (fm?.kind === FlowMessageKind.TICKET_EVENT) {
        // The person who asked is told by the bar that takes the composer's place (``TicketClosedBar``), not by a line.
        if (isClosed && isHelpdeskConversation && isConversationOwner && id === lastTicketEventId) return null;
        return (
          <div
            key={item.key}
            data-testid="ticket-event-line"
            className="py-0.5 text-center text-[11px] italic text-muted-foreground/80"
          >
            {fm.text}
          </div>
        );
      }
      // What the support agent wrote to the team side (a screened reference) and the internal agent's steer into the
      // agent's ticket: slim lines with a status, not bubbles.
      if (fm?.kind === FlowMessageKind.GUEST_MESSAGE && fm.guest_message) {
        return (
          <GuestMessageLine
            key={item.key}
            guestMessage={fm.guest_message}
            conversationId={conversationId}
            senderName={fm.sender_name ?? ''}
            senderId={fm.sender_id}
            text={fm.text ?? ''}
            timestamp={item.timestamp}
          />
        );
      }
      if (fm?.kind === FlowMessageKind.STEER && fm.steer) {
        return (
          <SteerLine
            key={item.key}
            steer={fm.steer}
            senderName={fm.sender_name ?? ''}
            senderId={fm.sender_id}
            text={fm.text ?? ''}
            timestamp={item.timestamp}
          />
        );
      }
      // Hub-only secured-transfer frames (a sealed value, its ack, a promise, a request) are never chat rows; one
      // that arrived without its kind is removed on the next sync — never shown meanwhile.
      if (fm && HUB_ONLY_KINDS.has(String(fm.kind))) return null;
      if (drawnByLine(fm)) return null;
      if (fm?.kind === FlowMessageKind.SEALED_NOTE) {
        return <SealedNoteLine key={item.key} text={fm.text ?? ''} />;
      }
      // One plan session per conversation. Once any session exists (or
      // is in-flight) every spec-bearing bubble shows the "Open" link
      // pointing at the same session — and the chip is suppressed
      // everywhere so we never offer to spawn a duplicate.
      return (
        <FlowMessageBubble
          key={item.key}
          messageId={id}
          fm={fm}
          timestamp={item.timestamp}
          task={task}
          participants={participants}
          rosterReady={rosterReady}
          run={convRun}
          runStatus={convRunStatus}
          onOpenRun={onOpenRun}
          onImplementPlan={task && !openPlanSession ? runImplementPlan : undefined}
          onOpenPlanSession={openPlanSession}
          onViewPlan={runViewPlan}
          isSelected={(selectedMessageIds ?? []).includes(id)}
          onSelect={onSelectMessage ? () => onSelectMessage(id) : undefined}
          isConversationOwner={isConversationOwner}
          onDeleteMessage={handleDeleteMessage}
          deleteForEveryone={conversation?.remote === true}
          selfIds={selfIds}
          isHelpdesk={isHelpdeskConversation}
          diagnosisFound={diagnosisFound}
          requesterId={conversation?.initiated_by ?? null}
          deskName={deskName}
          conversationTitle={conversation?.title}
          appActions={appActionsOf(id)}
          viewerCloudUserId={cloudUserId}
          attachmentProjectId={attachmentProjectId}
          messageAttachments={attachmentsByMessage.get(id)}
          showEmailHeaders={!!agentId}
          channelTraits={channelTraits}
          known={known}
          lifecycle={lifecycles?.get(id) ?? null}
          canAutomate={!mobile && dataContext.caps.localFiles}
          automateSession={automateSessions.get(id) ?? null}
          automationSession={automationSessions.get(id) ?? null}
          session={manualSessions.get(id) ?? null}
          onDetachSession={detachSession}
          quoted={quotedFor(fm)}
          onReply={channelSpec?.replies ? setReplyTo : undefined}
          messageTask={taskOfMessage(id) ?? threadTask}
          onTaskIt={handleTaskIt}
          taskPeople={taskPeople}
          onLaunchWorker={mobile ? undefined : launchWorkerOnMessage}
          promptCall={promptCallFor(id)}
          messageForm={messageFormFor(id)}
          formAnswers={formAnswersFor(id)}
          callPeerName={otherParticipant?.name ?? otherParticipant?.email ?? null}
          continuation={continuation}
          latest={item.key === latestBubbleKey}
          honourSenderName={isRemoteControl}
          remoteControlQuestion={
            remoteControlQuestions.has(id)
              ? {
                  ...remoteControlQuestions.get(id)!,
                  // A locked machine takes no answer; the strip above says how to unlock.
                  onPick: remoteLocked ? undefined : answerRemoteControlQuestion,
                }
              : null
          }
        />
      );
    }
    const id = item.draft.id ?? '';
    const draftBubble = {
      messageId: id,
      fm: item.draft,
      timestamp:
        item.draft.created_date instanceof Date
          ? item.draft.created_date.toISOString()
          : (item.draft.created_date ?? ''),
      task,
      participants,
      rosterReady,
      attachmentProjectId,
    };
    if (item.draft.is_private) {
      return (
        <PrivateMessageFrame key={item.key} fm={item.draft} channel={!!channel} onDone={() => void refetch()}>
          <FlowMessageBubble {...draftBubble} />
        </PrivateMessageFrame>
      );
    }
    return (
      <FlowMessageBubble
        key={item.key}
        {...draftBubble}
        isDraft
        onDraftSent={() => void refetch()}
        isSelected={!!id && (selectedMessageIds ?? []).includes(id)}
        onSelect={onSelectMessage && id ? () => onSelectMessage(id) : undefined}
      />
    );
  };

  // "You're the only participant" notice — computed, never persisted. Shown
  // under the last message when the local user sends into a shared
  // conversation whose roster has shrunk to just them (everyone else left),
  // so they know nobody will see it. See shouldShowSoloSendNotice.
  const lastItem = orderedItems.length > 0 ? orderedItems[orderedItems.length - 1] : null;
  const lastMessageSenderId =
    lastItem?.kind === ConversationItemKind.POINTER ? (messagesById.get(lastItem.messageId)?.sender_id ?? null) : null;

  // Surface the most-recent message id so the parent's Context tab can default
  // to it when the user hasn't clicked anything yet.
  const mostRecentMessageId = useMemo<string | null>(() => {
    for (let i = orderedItems.length - 1; i >= 0; i--) {
      const item = orderedItems[i];
      const id = item.kind === ConversationItemKind.POINTER ? item.messageId : (item.draft.id ?? null);
      if (id) return id;
    }
    return null;
  }, [orderedItems]);
  useEffect(() => {
    onMostRecentMessageChange?.(mostRecentMessageId);
  }, [mostRecentMessageId, onMostRecentMessageChange]);

  // Pull the (earliest) selected message into view whenever the selection
  // changes. `block: nearest` makes this a no-op when the bubble is already
  // on screen, so single-bubble clicks don't yank the scroll. Cross-message
  // selections (entity click → N origins) scroll to the first one in
  // conversation order — same id every render, so we still only scroll on
  // genuine selection changes. The "set" identity is compared via the joined
  // string so a re-render of the same array doesn't re-fire.
  //
  // Two-phase (arm → fire) so URL deep links (/conversation/<id>/message/<id>)
  // work: on a cold load the selection lands before the bubbles have rendered
  // (messages stream in via the live query), so a single same-tick
  // querySelector would miss. The pending id stays armed until the target
  // exists in the DOM — the fire effect re-runs as messages/items land.
  const selectionKey = (selectedMessageIds ?? []).join(',');
  const scrollTargetId = (selectedMessageIds ?? [])[0] ?? null;
  const pendingScrollIdRef = useRef<string | null>(null);
  const prevSelectionKeyRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    const prev = prevSelectionKeyRef.current;
    prevSelectionKeyRef.current = selectionKey;
    if (prev === selectionKey) return; // re-render of the same selection
    pendingScrollIdRef.current = scrollTargetId;
  }, [selectionKey, scrollTargetId]);
  useEffect(() => {
    const target = pendingScrollIdRef.current;
    if (!target) return;
    const el = document.querySelector<HTMLElement>(`[data-testid="message-bubble-${CSS.escape(target)}"]`);
    if (!el) return; // bubble not rendered yet — retry on the next data tick
    pendingScrollIdRef.current = null;
    el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [selectionKey, orderedItems, messagesById]);

  // Read-ack emission: when the conversation panel is open, batch-mark all
  // current pointers as `received`. The hub honors monotonicity + sender-skip
  // server-side, so re-acking already-received or own-sent messages is a
  // cheap no-op. Debounced 250ms to coalesce bursts (e.g. catch-up).
  const ackedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    // A channel's messages were delivered by the channel, not the hub: there is no hub receipt to send.
    if (channel || pointers.length === 0) return;
    const candidates = pointers.map((p) => p.id).filter((id) => id && !ackedRef.current.has(id));
    if (candidates.length === 0) return;
    const handle = setTimeout(() => {
      candidates.forEach((id) => ackedRef.current.add(id));
      void markFlowMessagesReceived(candidates).catch(() => {
        // Network/hub failure shouldn't crash the UI. Reset our tracker so
        // the next pointer change will retry.
        candidates.forEach((id) => ackedRef.current.delete(id));
      });
    }, 250);
    return () => clearTimeout(handle);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channel, pointers.map((p) => p.id).join(',')]);

  // Help-desk (support) ticket: replies are masked to a single brand
  // identity, and the real responder's sender_id is intentionally absent from
  // the guest's (redacted) roster — so the bubble must not flag it as an
  // unknown sender. See HelpdeskConfig / the hub sender_name masking.
  const isHelpdeskConversation = isHelpdeskKind(conversation?.kind);
  // The desk's name as the requester reads it: the hub writes it on its own ticket events, and on every staff reply.
  const deskName = useMemo(() => {
    if (!isHelpdeskConversation) return null;
    for (const fm of messagesById.values()) {
      if (fm.kind === FlowMessageKind.TICKET_EVENT && fm.ticket_event?.by !== 'requester' && fm.sender_name?.trim()) {
        return fm.sender_name.trim();
      }
    }
    return null;
  }, [isHelpdeskConversation, messagesById]);
  const { project: currentProject } = useProject();
  const attachmentProjectId = resolveAttachmentProjectId(task, conversation, currentProject?.id);
  // "Task it": the tasks made from this conversation's messages (one query), and the one-click create.
  const messageTasks = useMessageTasks(conversationId);
  // A task thread's message names its task (the channel puts it in the message's shared context), so the
  // thread shows — and acts on — the same chips as the message the task was made from. One pass: which
  // task each message names, and so which task each thread is about.
  const refs = useMemo(() => {
    const byMessage = new Map<string, string>();
    const byThread = new Map<string, string>();
    for (const [id, fm] of messagesById) {
      const ref = (fm.sharedContextEntities ?? []).find((tid) => tid.type === Task.type);
      if (!ref) continue;
      byMessage.set(id, String(ref.id));
      if (fm.thread_id && !byThread.has(fm.thread_id)) byThread.set(fm.thread_id, String(ref.id));
    }
    return { byMessage, byThread, ids: [...new Set(byMessage.values())] };
  }, [messagesById]);
  const refTasks = useEntityBatch<Task>(Task.type, refs.ids);
  const refTaskById = useMemo(() => new Map(refTasks.map((task) => [task.id, task])), [refTasks]);
  const threadTaskOf = (threadId: string): Task | null => refTaskById.get(refs.byThread.get(threadId) ?? '') ?? null;
  const taskOfMessage = (id: string): Task | null =>
    messageTasks.get(id) ?? refTaskById.get(refs.byMessage.get(id) ?? '') ?? null;
  const myEmail = useMyEmail();
  const myUserId = useAuth().cloudUser?.id ?? null;
  const handleTaskIt = useCallback(
    (message: TaskableMessage) => void taskIt(message, { me: myEmail, meId: myUserId, projectId: attachmentProjectId }),
    [myEmail, myUserId, attachmentProjectId],
  );
  // Staged bundle attachments (one query for the whole panel). Drives the
  // dashed staged chips + review modal in each bubble.
  const { byMessage: attachmentsByMessage } = useConversationMessageAttachments(conversationId);

  // The conversation owner (initiated_by == the local cloud user) may delete ANY
  // message; a sender, their own while it is fresh. The per-bubble sender check is done
  // inside FlowMessageBubble — this only supplies the owner half of the gate.
  const { cloudUser } = useAuth();
  const cloudUserId = conversationSenderId(cloudUser?.id, useCloudStatus().login.user);
  const taskPeople = useMemo(
    () => ({ members: participants ?? [], me: myEmail, cloudUserId, sourceBacked: !!channel }),
    [participants, myEmail, cloudUserId, channel],
  );
  // Every id this account sends under: the cloud user, and the backend's local user (which `localUser`
  // is not while signed in) — a message a channel projected as ours names the latter.
  const localUserId = localUser?.id;
  const bootstrapUserId = dataContext.bootstrapInfo?.user?.id;
  const selfIds = useMemo(
    () => [cloudUserId, localUserId, bootstrapUserId],
    [cloudUserId, localUserId, bootstrapUserId],
  );
  // Owner = the hub's initiated_by OR the local user holds role "owner" in the roster.
  const isConversationOwner =
    !!cloudUserId &&
    ((!!conversation?.initiated_by && conversation.initiated_by === cloudUserId) ||
      (participants ?? []).some((p) => p.user_id === cloudUserId && p.roles?.includes('owner')));
  // On a ticket, this account is the person asking: everyone on the desk's side reads as the desk.
  const iAmTheRequester =
    isHelpdeskConversation && !!conversation?.initiated_by && selfIds.includes(conversation.initiated_by);

  // Open-to-read (URL-first): viewing a conversation marks its latest received message read —
  // the mutation lives on the mounted view, so the Stream Inbox row click / banner click / direct
  // link only navigate (single writer: navigation → view → action).
  const latestId = latestPointer(pointers)?.id;
  useMarkLatestRead(latestId ? messagesById.get(latestId) : undefined, cloudUserId, localUser?.id, agentId);
  // A Monitoring conversation also tells the hub its issues were seen.
  useMarkIssuesSeen(conversation?.kind, messagesById, selfIds);

  // The app this conversation is shown through, when it has one. It reads the messages this view draws.
  const appMessages = useMemo(() => [...messagesById.values()].filter((fm) => !drawnByLine(fm)), [messagesById, drawnByLine]);
  const appViewer = useMemo(
    () => ({
      selfIds,
      nameOf: (fm: FlowMessage) =>
        writerOf(known, fm, conversation).knownAs || participantLabelByUserId(participants, fm.sender_id) || fm.sender_name || '',
      entitiesOf: attachedEntities,
    }),
    [selfIds, participants, known, conversation],
  );
  const opensOnApp = conversation?.channel_spec?.opens_on_app;
  const app = useConversationApp({
    conversation,
    messages: appMessages,
    selected: selectedMessageIds?.[0],
    viewer: appViewer,
    drawer: appDrawer,
    page: !embed && !!currentDock?.showsAppPage(opensOnApp),
    onPage: (open) =>
      dockNavigation.openDock(
        DockPointer.forConversation(conversationId, { agentId, app: open ? 'page' : opensOnApp ? 'chat' : undefined }),
      ),
    showMessage: (id) => onSelectMessage?.(id),
  });
  const appActionsOf = (id: string) => {
    const actions = app.shown?.actions?.[id];
    return actions ? { actions, press: (action: AppAction, words: string) => app.press(action, words, id) } : null;
  };
  // The messages the app folded and Flowpad lets it: drawn as one line where they are, opened in place.
  const [openFolds, setOpenFolds] = useState<ReadonlySet<string>>(() => new Set());
  const folded = app.shown?.fold;
  const feedRows = useMemo(() => {
    const asked = new Set(folded);
    if (!asked.size) return groupedItems;
    const asks = (id: string) => calls.callByMessage.has(id) || forms.formByMessage.has(id) || linesAt.has(id);
    return foldFeed(groupedItems, (item) => {
      const fm = item.kind === ConversationItemKind.POINTER ? messagesById.get(item.messageId) : null;
      return !!fm?.id && asked.has(fm.id) && !selectedMessageIds?.includes(fm.id) && mayFold(fm, selfIds, asks);
    });
  }, [groupedItems, folded, messagesById, calls, forms, linesAt, selfIds, selectedMessageIds]);

  // Delete a message everywhere. The loader/live-query owns the list, so we
  // only fire the SDK action and let the resulting data-op re-render the view
  // (no optimistic list mutation — URL/loader-first).
  const handleDeleteMessage = useCallback((messageId: string) => {
    void new FlowMessage({ id: messageId }).remove().catch((err) => {
      console.error('[conversation] delete message failed', messageId, err);
    });
  }, []);

  const [hubSyncing, setHubSyncing] = useState(false);
  // Full reload: messages AND members. The button is the user's explicit
  // "pull everything fresh from the hub" — so it force-reloads the roster
  // (refreshMembers re-fetches, bypassing the per-instance members cache),
  // re-syncs this conversation's messages, and re-reads the conversation
  // entity. Each leg is independent + best-effort so one offline hop doesn't
  // block the others.
  const handleRefresh = useCallback(async () => {
    setHubSyncing(true);
    try {
      await Promise.allSettled([
        // Pulling the hub into the local copy is the desktop's; the hub page reads the hub itself.
        ...(isHubOnly()
          ? []
          : [fetchConversations(agentId ?? undefined), syncConversationMessages(conversationId, agentId ?? undefined)]),
        refreshMembers(),
      ]);
      await refetch();
    } finally {
      setHubSyncing(false);
    }
  }, [agentId, refetch, refreshMembers, conversationId]);

  const [pickingUp, setPickingUp] = useState(false);
  const isParticipant = !!cloudUserId && (participants ?? []).some((p) => p.user_id === cloudUserId);
  const { canPickup, canSettle } = ticketAffordances({
    helpdesk: isHelpdeskConversation,
    cloudUserId,
    // A ticket the hub does not hold yet was written here: I am the one who asked, not desk staff.
    isOwner: isConversationOwner || !isHubHeld(conversation),
    isParticipant,
    pickedByOther: (conversation?.picked_up_by ?? []).some((id) => id !== cloudUserId),
  });
  const outsideStaff = canSettle && !isParticipant;
  useEffect(() => {
    if (replyPickedUp(outsideStaff, lastMessageSenderId, cloudUserId)) void refreshMembers();
  }, [outsideStaff, lastMessageSenderId, cloudUserId, refreshMembers]);

  const showSoloNotice = shouldShowSoloSendNotice({
    remote: conversation?.remote === true,
    helpdesk: isHelpdeskConversation,
    rosterReady,
    participants: participants ?? [],
    cloudUserId,
    lastItem,
    lastMessageSenderId,
  });
  // The other participant of a 1:1 shared conversation is the HOST every
  // prompt runs on. The peer's user_id must be RESOLVED (an unresolved roster
  // row passes the filter with user_id null) before the composer offers to
  // run there.
  const otherParticipant = useMemo(
    () => (participants ?? []).find((p) => p.user_id !== cloudUserId) ?? null,
    [participants, cloudUserId],
  );
  const sessionHost = useMemo(
    () =>
      conversation?.remote === true &&
      rosterReady &&
      (participants ?? []).length === 2 &&
      !!cloudUserId &&
      !!otherParticipant?.user_id
        ? {
            name: otherParticipant.name ?? otherParticipant.email ?? null,
            hasOpenSession: [...sessionsById.values()].some((s) => !isSessionTerminal(s.status)),
          }
        : null,
    [conversation?.remote, rosterReady, participants, cloudUserId, otherParticipant, sessionsById],
  );
  const openLiveSession = useCallback(
    (sessionId: string) => {
      dockNavigation.openDock(DockPointer.forLiveSession(sessionId));
    },
    [dockNavigation],
  );
  // The composer's live-session icon: open the conversation's session — the backend
  // starts one (and asks the host) when none is open — and land in its view.
  const ensureCloudLogin = useCloudLoginGate();
  // A second click while the first start is in flight is ignored.
  const startingLiveSession = useRef(false);
  const startLiveSession = useCallback(async () => {
    if (!conversationId || startingLiveSession.current) return;
    startingLiveSession.current = true;
    try {
      const gate = await ensureCloudLogin();
      if (!gate.ok) {
        notify.error({ title: gate.error, forceToast: true });
        return;
      }
      const session = await RemoteWorkerSession.start(conversationId);
      openLiveSession(session.id);
    } catch (e) {
      notify.error({ title: t`Could not start the live session`, message: String(e), forceToast: true });
    } finally {
      startingLiveSession.current = false;
    }
  }, [conversationId, ensureCloudLogin, openLiveSession, t]);

  /** Send the answer the host held back; the card reads "sent" from the message itself. */
  const sendHeldReply = async (reply: FlowMessage) => {
    try {
      const gate = await ensureCloudLogin();
      if (!gate.ok) throw new Error(gate.error);
      await reply.sendDraft();
    } catch (e) {
      notify.error({ title: t`Could not send the answer`, message: errorMessage(e, ''), forceToast: true });
    }
  };

  const [settling, setSettling] = useState(false);
  const isClosed = isClosedConversation(conversation?.status);

  /** The asker reopens their closed ticket from its bar; the desk's staff move a ticket from its status button. */
  const handleReopen = useCallback(async () => {
    setSettling(true);
    try {
      await settleTicket(conversationId, 'reopen');
      await handleRefresh();
    } catch (err) {
      console.error('[conversation] reopen failed', conversationId, err);
    } finally {
      setSettling(false);
    }
  }, [conversationId, handleRefresh]);
  // The asker of a closed ticket: who closed it (the desk by its name, else the asker) and when.
  const closedEvent = lastTicketEventId ? messagesById.get(lastTicketEventId) : undefined;
  const closedNotice =
    isClosed && isHelpdeskConversation && isConversationOwner && closedEvent
      ? {
          closedBy:
            closedEvent.sender_id === conversation?.initiated_by ? null : closedEvent.sender_name || t`The help desk`,
          at: closedEvent.sent_at ?? closedEvent.created_date,
        }
      : null;

  // The status button: the hub calls that reach the chosen state, one after the other, then one refresh.
  const ticket =
    canSettle && conversation
      ? conversationFacets({
          conv: conversation,
          members: participants,
          viewer: { email: myEmail ?? '', cloudUserId, localUserId: null },
          staffView: true,
        }).ticket
      : undefined;
  const handleStatus = useCallback(
    async (target: TicketState) => {
      const run: Record<TicketVerb, () => Promise<unknown>> = {
        close: () => settleTicket(conversationId, 'close'),
        reopen: () => settleTicket(conversationId, 'reopen'),
        pickup: () => pickupConversation(conversationId),
        return: () => releaseTicket(conversationId),
      };
      const steps = ticketStatusSteps(target, { closed: isClosed, mine: isParticipant });
      if (steps.length === 0) return;
      setSettling(true);
      try {
        for (const verb of steps) await run[verb]();
        await handleRefresh();
      } catch (err) {
        console.error('[conversation] status change failed', conversationId, target, err);
      } finally {
        setSettling(false);
      }
    },
    [conversationId, isClosed, isParticipant, handleRefresh],
  );

  // An embedded side that may not be written on yet says why, in place of its placeholder.
  const lockedText = !embed?.locked ? null : isClosed ? embed.locked.closed : canPickup ? embed.locked.unpicked : null;
  const onFeed = embed?.onFeed;
  const staff = embed?.staff;
  useEffect(() => {
    if (!onFeed) return;
    const asker = conversation?.initiated_by ?? null;
    const selfName = participantLabelByUserId(participants, cloudUserId) || localUser?.name;
    const activity = (item: (typeof groupedItems)[number]) => {
      if (!isHelpdeskConversation || !asker) return null;
      if (item.kind === ConversationItemKind.SESSION_ANCHOR) {
        const session = sessionsById.get(item.sessionId);
        return session
          ? activityOf({
              fromAsker: false,
              who: session.guest_name ?? '',
              sessionAsk: session.requested_turn_kinds ?? [],
              sessionEnded: isSessionTerminal(session.status),
            })
          : null;
      }
      if (item.kind !== ConversationItemKind.POINTER) return null;
      const fm = messagesById.get(item.messageId);
      if (!fm) return null;
      return activityOf({
        fromAsker: ticketSenderId(fm) === asker || fm.ticket_event?.by === 'requester',
        who: ticketActorName(fm, { participants, staff, selfIds, selfName }),
        ticketEvent: fm.kind === FlowMessageKind.TICKET_EVENT ? (fm.ticket_event?.event ?? null) : null,
        sessionEvent: fm.kind === FlowMessageKind.SESSION_EVENT ? sessionEventOf(fm) : null,
      });
    };
    onFeed({
      items: groupedItems.map((item) => ({ key: item.key, sortAt: item.sortAt, activity: activity(item) })),
      hasOlder,
      loadOlder,
      loaded: feedLoaded,
      requester:
        (asker &&
          (participantLabelByUserId(participants, asker) ||
            [...messagesById.values()].find((fm) => ticketSenderId(fm) === asker)?.sender_name)) ||
        null,
    });
    // `loadOlder` changes with every loaded page; the feed it pages is what matters here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    onFeed,
    groupedItems,
    hasOlder,
    feedLoaded,
    messagesById,
    conversation?.initiated_by,
    isHelpdeskConversation,
    participants,
    staff,
    selfIds,
    localUser?.name,
    sessionsById,
    cloudUserId,
  ]);

  const handlePickup = useCallback(async () => {
    setPickingUp(true);
    try {
      await pickupConversation(conversationId);
      await handleRefresh();
    } catch (err) {
      console.error('[conversation] pickup failed', conversationId, err);
    } finally {
      setPickingUp(false);
    }
  }, [conversationId, handleRefresh]);

  /** One feed item; embedded, it sits where the host's timeline puts it. */
  const placed = (key: string, node: ReactNode) =>
    embed ? (
      <div key={key} style={embed.place(key)} className="min-w-0" data-feed-item={key}>
        {node}
      </div>
    ) : (
      <Fragment key={key}>{node}</Fragment>
    );

  const statusControl = ticket ? (
    <TicketStatusControl
      ticket={ticket}
      mine={isParticipant}
      deskOwner={!!embed?.deskOwner}
      busy={settling}
      onChoose={(target) => void handleStatus(target)}
    />
  ) : null;
  /** The one place a ticket is managed from: its status, a quick pick up, and refresh. */
  const toolbar = (
    <>
      {statusControl}
      {canPickup && !isClosed && (
        <button
          type="button"
          onClick={() => void handlePickup()}
          disabled={pickingUp}
          title={t`Join this support ticket. Replying picks it up too.`}
          data-testid="pickup-conversation-button"
          className={`${ticketActionClassName} border-transparent bg-primary text-primary-foreground shadow-sm hover:bg-primary/90`}
        >
          <LifeBuoy className="h-4 w-4" />
          {pickingUp ? <Trans>Picking up…</Trans> : <Trans>Pick up</Trans>}
        </button>
      )}
      <button
        type="button"
        onClick={() => void handleRefresh()}
        title={channel ? t`Refresh (checks the channel for new messages)` : t`Refresh (pulls from hub)`}
        data-testid="refresh-conversation-button"
        className="flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
      >
        <RefreshCw className={`h-4 w-4 ${hubSyncing ? 'animate-spin' : ''}`} />
      </button>
    </>
  );
  const controls = (
    <>
      {approveSessionPicker}
      {/* Its own row: a refusal spans the width under the buttons instead of squeezing beside them. */}
      {conversation && (
        <ConversationActions
          conversation={conversation}
          messages={conversationMessages}
          selfIds={selfIds}
          app={app}
          onDone={() => void handleRefresh()}
        />
      )}
      {/* A ticket page draws the toolbar in its Team header; anywhere else it is a row of its own. */}
      {embed ? (
        embed.toolbarSlot && createPortal(toolbar, embed.toolbarSlot)
      ) : (
        <div className="flex items-center justify-end gap-2">{toolbar}</div>
      )}
    </>
  );

  /** One row of the feed: a thread, a live session, or a message. */
  const linesUnder = (item: (typeof groupedItems)[number]) => {
    if (item.kind === ConversationItemKind.THREAD_GROUP)
      return assetLines.filter((line) => messagesById.get(line.message_id)?.thread_id === item.threadId);
    const own = item.kind === ConversationItemKind.SESSION_ANCHOR ? item.anchor : item;
    return (own.kind === ConversationItemKind.POINTER && linesAt.get(own.messageId)) || [];
  };
  const drawRow = (item: (typeof groupedItems)[number]) => {
    const lines = linesUnder(item);
    if (!lines.length) return drawItem(item);
    return (
      <div className="flex flex-col gap-3">
        {drawItem(item)}
        {lines.map((line) => (
          <AssetExchangeLine
            key={line.asset.typeid}
            conversationId={conversationId}
            line={line}
            // The app this conversation is shown through opens here, on the page it offers for it.
            open={line.local && line.local === app.webApp ? app.openPage : undefined}
          />
        ))}
      </div>
    );
  };
  const drawItem = (item: (typeof groupedItems)[number]) => {
    if (item.kind === ConversationItemKind.THREAD_GROUP) {
      return (
        <ThreadStack
          messageCount={item.messageCount}
          onOpenThread={onThreadNavigate ? () => onThreadNavigate(item.threadId) : undefined}
        >
          {renderConversationItem(item.head, threadTaskOf(item.threadId))}
        </ThreadStack>
      );
    }
    if (item.kind === ConversationItemKind.SESSION_ANCHOR) {
      const session = sessionsById.get(item.sessionId) ?? null;
      const role = sessionRole(session, cloudUserId);
      const turns = turnsBySession.get(item.sessionId);
      const failedPrompt = turns?.failed;
      const promptRequest = !!session?.isPromptRequest;
      const reply = promptRequest ? turns?.reply : null;
      return (
        // The session's ONE line — a live session's opening prompt (or request)
        // is not drawn as a bubble; the turns live in the session view. A prompt
        // request keeps the sender's message: its text and prompt ARE the request.
        <div data-testid="session-anchor" className="flex flex-col gap-1">
          {promptRequest && (
            <PromptRequestAnswerContext.Provider
              value={
                role === 'host' && session && sessionCardState(session.status) === 'pending'
                  ? {
                      onRun: () => approveSession(session, { replyPolicy: SessionReplyPolicy.REVIEW }),
                      onDecline: () => session.decline(),
                    }
                  : null
              }
            >
              {renderConversationItem(item.anchor)}
            </PromptRequestAnswerContext.Provider>
          )}
          <SessionCard
            sessionId={item.sessionId}
            session={session}
            role={role}
            otherName={iAmTheRequester ? deskName : null}
            promptCount={item.promptCount}
            replyCount={item.replyCount}
            onOpen={() => openLiveSession(item.sessionId)}
            onApprove={
              role === 'host' && session ? (turnKinds) => approveSession(session, { turnKinds }) : undefined
            }
            onDecline={role === 'host' && session ? () => session.decline() : undefined}
            onDisconnect={role !== 'observer' && session ? () => session.disconnect() : undefined}
            lastPromptFailed={!!turns?.failed}
            runningPrompt={turns?.pending ?? null}
            chatProcessId={role === 'host' ? (session?.host_process_id ?? null) : null}
            onRun={
              role === 'host' && session
                ? (replyPolicy: SessionReplyPolicy) => approveSession(session, { replyPolicy })
                : undefined
            }
            resultText={reply ? resultTextOf(reply) : null}
            onSendResult={role === 'host' && reply?.is_draft ? () => sendHeldReply(reply) : undefined}
            promptText={turns?.prompt ?? null}
            lastTurn={isHelpdeskConversation ? (turns?.lastAnswered ?? null) : null}
            runSummary={role === 'guest' && promptRequest ? (turns?.runSummary ?? null) : null}
            onRunAgain={
              role === 'host' && promptRequest && session
                ? () => session.runAgain()
                : role === 'guest' && promptRequest && turns?.prompt && conversationId
                  ? () => retryFailedPrompt(conversationId, null, turns.prompt!)
                  : undefined
            }
            onRetry={
              role === 'guest' && failedPrompt && conversationId
                ? () => retryFailedPrompt(conversationId, item.sessionId, failedPrompt.text)
                : undefined
            }
          />
          {/* Only a live session: an old one's process may be busy with something else. */}
          {role === 'host' &&
            session &&
            !promptRequest &&
            isSessionActive(session.status) &&
            !isSessionExpired(session, Date.now()) && (
              <div className="px-2">
                <LiveSessionActivity session={session} />
              </div>
            )}
        </div>
      );
    }
    return renderConversationItem(item, null, continuations.has(item.key));
  };

  const feed = (
    <>
      {threadId && !isHelpdeskConversation && (
        <ThreadHeader
          title={currentThread?.title ?? ''}
          messageCount={currentThread?.message_count ?? null}
          onShowAll={onThreadNavigate ? () => onThreadNavigate(null) : undefined}
        />
      )}
      {!embed && hasOlder && orderedItems.length > 0 && (
        <div className="flex justify-center">
          <button
            type="button"
            disabled={loadingOlder}
            onClick={() => void loadOlder()}
            data-testid="conversation-load-older"
            className="rounded px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-60"
          >
            {loadingOlder ? <Trans>Loading…</Trans> : <Trans>Load older messages</Trans>}
          </button>
        </div>
      )}
      {orderedItems.length === 0 ? (
        !embed && (
          <p className="text-xs italic text-muted-foreground/60">
            <Trans>No messages yet.</Trans>
          </p>
        )
      ) : (
        <div className={embed ? 'contents' : 'flex flex-col gap-3'}>
          {feedRows.map((row) => {
            if (!isFoldedRun(row)) return placed(row.key, drawRow(row));
            const [first, ...rest] = row.folded;
            const open = openFolds.has(row.key);
            return (
              <Fragment key={row.key}>
                {placed(
                  first.key,
                  <div className="flex flex-col gap-3">
                    <FoldedLine
                      count={row.folded.length}
                      label={
                        row.folded.every(
                          (item) => item.kind === ConversationItemKind.POINTER && isDiagnosis(messagesById.get(item.messageId)),
                        )
                          ? t`${diagnosisName} · automatic`
                          : null
                      }
                      open={open}
                      onToggle={() =>
                        setOpenFolds((held) => {
                          const next = new Set(held);
                          if (!next.delete(row.key)) next.add(row.key);
                          return next;
                        })
                      }
                    />
                    {open && drawRow(first)}
                  </div>,
                )}
                {open && rest.map((item) => placed(item.key, drawRow(item)))}
              </Fragment>
            );
          })}
        </div>
      )}
    </>
  );

  /** The lines that close the feed; they scroll with it (embedded, they sit with the composer, in its slot). */
  const notices = (
    <>
      {/* A channel's conversation is answered by the owning agent's run, not by this pane —
          so show that run working, and a caller mid-sentence, while it happens. */}
      {channel && (
        <ConversationLiveActivity conversationId={conversationId} run={convRun} messageCount={pointers.length} />
      )}

      {showSoloNotice && (
        <p data-testid="solo-participant-notice" className="text-[11px] italic text-muted-foreground/70">
          <Trans>You're the only participant in this conversation — no one else will see this message.</Trans>
        </p>
      )}

      {/* Deliberately does NOT name the outcome. Whether a reply is delivered
          or parked as a draft is the transport's business — Agentmail sends,
          the Gmail connector can only draft — and the composer learns which
          only when the send resolves. Copy that promised "drafted" was simply
          wrong half the time. The reply itself arrives in the feed by the
          ordinary ingest route once it exists. */}
      {sendingText && <SessionEventLine text={t`Sending in ${channelSpec?.title}: “${sendingText}”`} />}
      {notSent && (
        // Tinted with a red border; the words stay the foreground colour (red text on a dark theme does not read).
        <p
          className="mx-auto my-1 w-fit max-w-[80%] rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs"
          role="alert"
          data-testid="channel-reply-not-sent"
        >
          <span className="font-medium">
            <Trans>Not sent</Trans>
          </span>
          {notSent.text ? ` “${notSent.text}”` : ''} — {notSent.reason}
        </p>
      )}
      <ConversationEndedLine endedAt={conversation?.ended_at} />
      <SealedValuesPanel
        conversationId={conversationId}
        version={conversation?.updated_date ? String(conversation.updated_date) : null}
        members={memberRoster}
        projectId={attachmentProjectId}
      />
    </>
  );

  /** The input line: never part of the scroll. Held until the message window lands, which says if it is closed.
   *  A pending draft (e.g. an "Approve & Execute" auto-reply awaiting review) is its own editable bubble in the
   *  feed and does not block a fresh reply here: this composer never auto-creates a draft. */
  const composer = !feedLoaded ? null : closedNotice ? (
    <TicketClosedBar
      closedBy={closedNotice.closedBy}
      at={closedNotice.at}
      busy={settling}
      onReopen={() => void handleReopen()}
      onAskNew={() => requestUiAction('ask-for-help-dialog')}
    />
  ) : (
    <>
      {app.reply}
      <HelpRequestBar
        conversationId={conversationId}
        people={taskPeople}
        onLaunchWorker={
          mobile || !helpRequestId || manualSessions.has(helpRequestId)
            ? undefined
            : (worker) => launchWorkerOnMessage(helpRequestId, worker)
        }
      />
      <MessageComposer
        // One composer per conversation and thread: each holds its own draft.
        key={threadId ?? ''}
        draftThread={threadId ?? null}
        onRestoreReply={(id) => {
          const answered = messagesById.get(id);
          if (answered) setReplyTo(answered);
        }}
        conversationId={conversationId}
        onSent={() => void refetch()}
        // A source-backed conversation replies into its channel, not the hub.
        channel={channel}
        onChannelSent={(text) => {
          setNotSent(null);
          setSendingText(text);
        }}
        mentionable={embed?.mentionable ?? participants}
        viewerId={cloudUserId}
        placeholder={
          lockedText ??
          (remoteLocked
            ? remoteNotApproved
              ? t`This phone is not approved`
              : t`Locked`
            : isRemoteControl
              ? t`Message the assistant…`
              : (embed?.placeholder ?? composerPlaceholder))
        }
        disabled={!!lockedText || remoteLocked}
        onSend={sendItAgain}
        agentId={agentId ?? undefined}
        sessionHost={channelSpec && !channelSpec.hosts_sessions ? null : sessionHost}
        onStartLiveSession={() => void startLiveSession()}
        channelAcceptsFiles={!!channelSpec?.accepts_attachments}
        replyTo={
          replyTo
            ? { id: replyTo.id ?? '', ...summaryOf(replyTo), inThread: !channelSpec?.quotes }
            : null
        }
        onClearReply={() => setReplyTo(null)}
        threadTarget={threadTarget}
        onTaskIt={handleTaskIt}
      />
    </>
  );

  if (embed) {
    return (
      <>
        {embed.controlsSlot && createPortal(controls, embed.controlsSlot)}
        {app.frame}
        {feed}
        {embed.composerSlot &&
          createPortal(
            <div className="space-y-1.5">
              {notices}
              {composer}
            </div>,
            embed.composerSlot,
          )}
      </>
    );
  }
  // A phone has no bottom bar here: the message box says where what is typed goes.
  const place: Place = drivenNode
    ? { kind: RuntimeKind.DESKTOP, name: drivenMachine, closed: remoteLocked }
    : agentName
      ? { kind: RuntimeKind.AGENT, name: agentName }
      : ownPlace;
  const bar = placeBar(place);
  const input = mobile ? (
    <div {...bar} className={cn('mobile-place-message shrink-0', bar.className)}>
      <PlaceBadge place={place} />
      <div className="min-w-0 flex-1">{composer}</div>
    </div>
  ) : (
    <div className="shrink-0 px-4 py-2">{composer}</div>
  );
  const chat = (
    <FileDropZone className="flex min-h-0 flex-1 flex-col">
      {drivenNode && <RemoteControlBanner access={remoteAccess} machine={drivenMachine} />}
      <LatestScroll className="relative px-4 pt-3" after={input}>
        <div className="space-y-3">
          {controls}
          {feed}
          {notices}
          <AgentWorkLines conversationId={conversationId} messages={conversationMessages} />
        </div>
      </LatestScroll>
    </FileDropZone>
  );
  // On the app's page the chat stays mounted, unseen: it is what feeds the app.
  return (
    <>
      {app.page}
      <div className={app.page ? 'hidden' : 'contents'}>{chat}</div>
      {app.frame}
    </>
  );
}

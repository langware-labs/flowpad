import {
  AgenticProcess,
  ComputeNode,
  FlowElementTypes,
  isWorking,
  ProcessKind,
  type StatusBearingProcess,
  TypeId,
  type FlowData,
  type AgenticContext,
} from '@sdk';
import { FileDropZone } from '@src/components/conversation/file-drop';
import { appendUploadedFileRefs, uploadFilesToProcessInputDir } from '@src/utils/upload-to-input-dir';
import { useEntity } from '@sdk/react/hooks';
import { AutoScrollContainer, AutoScrollContainerHandle } from '@src/components/AutoScrollContainer';
import { ProcessStatusIndicator, getStatusLabel } from '@src/components/agentic-progress/shared/status-indicator';
import ExecutionMessage from './execution-message/execution-message';
import { useProject } from '@src/hooks/useProject';
import { cn } from '@src/lib/utils';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { History, MessageSquarePlus, Settings, Trash2, X } from 'lucide-react';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ExecutionSettingsPopover } from './ExecutionSettingsPopover';
import { notify } from '@src/notifications/notify';
import { CompactExecutionInput } from './CompactExecutionInput';
import { BackgroundWorkChip } from './BackgroundWorkChip';
import { QueueChip } from './QueueChip';
import { useInputHistory } from '@src/hooks/use-input-history';
import { splitLiveGroup, useTurnGroups, type TurnGroup } from '@src/components/floating-chat/groupTurnEvents';
import { ownerOf } from '@src/components/floating-chat/subagents';
import { nearestGroup, TurnGroupsList } from './TurnGroupsList';
import { useCurrentDock } from '@src/navigation/useDockNavigation';
import { LinkScope } from '@src/components/links/LinkHandlersContext';
import type { LinkSurface } from '@src/components/links/link-actions';
import { ChatActivityLine } from './ChatActivityLine';
import { SubagentList, SubagentStream, useSubagents } from './SubagentStreams';
import { EarlierHistoryButton } from './EarlierHistoryButton';
import { TurnEventChip } from '@src/components/floating-chat/TurnEventChip';
import { useObservedTurn } from './hooks/useObservedTurn';
import { useTurnActivity } from './hooks/useTurnActivity';
import { buildHistorySubline, pickHistoryTitle, WorkerIcon as HistoryWorkerIcon } from './history-row';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import { useWorkerHistory, type WorkerHistoryEntry } from '@src/hooks/useWorkerHistory';
import { selectHistoryProcesses } from './history-processes';
import { useProcessesForTarget } from './hooks/useProcessesForTarget';
import { useProcessesForProject } from './hooks/useProcessesForProject';
import { useAgenticProcessStream } from '@src/hooks/use-agentic-process-stream';
import { ChatPlanModeProvider } from '@src/components/terminal/interactive-terminal/chat-plan-mode-context';
import { PlanInteractionBar } from '@src/components/terminal/interactive-terminal/PlanInteractionBar';
import { SurfaceSwitchWaitNotice } from '@src/components/terminal/interactive-terminal/SurfaceSwitchWaitNotice';
import { AssetManagerButton } from '@src/components/asset-manager';
import { useLaunchingAgent } from '@src/hooks/use-launching-agent';
import { AgentIntroMessage } from '@src/components/agents/AgentIntroMessage';
import { normalizeWorkerType, type WorkerType } from '@src/components/workers/worker-types';
import { useDefaultWorkerType } from '@src/contexts/HarnessCapabilitiesContext';

const EMPTY_TURN_GROUPS: TurnGroup[] = [];
/** The in-flight send of a process not created yet — it has no id until the lazy create returns. */
const CREATING_PROCESS = 'creating';

/** Newest-first, on whichever timestamp the row carries. */
const byRecency = (processes: readonly AgenticProcess[]): AgenticProcess[] =>
  [...processes].sort((a, b) => {
    const ta = new Date(a.updated_date || a.created_date || 0).getTime();
    const tb = new Date(b.updated_date || b.created_date || 0).getTime();
    return tb - ta;
  });

const isUserMessage = (m: FlowData) =>
  m.elementType === FlowElementTypes.USER_MESSAGE || (m.attributes && m.attributes.role === 'user');

interface EntityExecutionPanelProps {
  /**
   * VFS path the session is keyed to, stored as-is in
   * `AgenticProcess.target_typeid_str`. Either an entity TypeId string
   * (`"agent-<uuid>"`, `"plan-<uuid>"`, …) or a `<typeid>/<sub_path>` form
   * (`"compute_node-<id>/Users/.../foo.md"` for a per-document session). Null
   * disables the panel (send is guarded on non-empty target).
   */
  target: string | null;
  /**
   * Discriminator for the AgenticProcess this panel owns. Threaded into both
   * the `useProcessesForTarget` filter (so chat & execution panels for the
   * same target don't see each other's history) and the lazy `createProcess`
   * call (so newly-spawned processes get tagged correctly).
   */
  processType: ProcessKind;
  className?: string;
  /**
   * Optional host-owned process creation seam. Omit to keep the established
   * local ComputeNode.createProcess flow. Deployed Agent chat injects the
   * Hub's Agent.useDeployment flow and still returns a normal AgenticProcess.
   */
  createProcess?: () => Promise<AgenticProcess>;
  /** Constrain process discovery to one cloud Deployment. */
  deploymentId?: string;
  /** `vibe` when this panel's process owns the vibe Display beside it: a link click shows there. */
  linkSurface?: LinkSurface;
  /**
   * Invoked once, right after the backing `AgenticProcess` is created and before
   * the first `prompt()`. Use to pre-configure the process (e.g. for sub-agent files,
   * `(proc) => proc.loadEmbeddedSubagent(path)`). Not called when an existing process
   * is picked up from `useProcessesForTarget`.
   */
  onProcessCreated?: (process: AgenticProcess) => Promise<void> | void;
  /**
   * Caret line (1-indexed, on-disk) from the host editor. Rendered as a left-side
   * "line N" badge in the panel header. Null/undefined hides the badge.
   */
  cursorLine?: number | null;
  /** Tooltip for the settings button. Defaults to "Settings". */
  settingsLabel?: string;
  /** Tooltip for the new-session button. Defaults to "New execution". */
  newSessionLabel?: string;
  /** Tooltip for the history button. Defaults to "Execution history". */
  historyLabel?: string;
  /**
   * When set, the history trigger renders as a labeled pill (History icon +
   * this text, e.g. "Recent") instead of the bare icon button. Vibe uses this
   * to surface a first-class "Recent" affordance next to its "New" pill.
   */
  historyTriggerLabel?: string;
  /**
   * Place the history trigger on the LEFT of the header row (right after the
   * leadingSlot) instead of its default right-side slot. Vibe groups "New" +
   * "Recent" together on the left.
   */
  historyOnLeft?: boolean;
  /** Optional content rendered immediately after the (left-placed) history
   *  trigger — e.g. Vibe's "Collaborate" button next to the "Recent" pill. The
   *  function form receives the chat on screen (the assistant's help button
   *  offers it as the ask's transcript). */
  afterHistorySlot?: React.ReactNode | ((state: { activeProcess: AgenticProcess | null }) => React.ReactNode);
  /**
   * Opt in to a PROJECT-scoped history list (`useProcessesForProject`) instead
   * of the default target-scoped one. For a project-level composer — Vibe —
   * "past chats" means every conversational session of the project, not only
   * the ones sharing this panel's `target`: a session launched from a
   * diagnosis or a transcript is keyed to THAT entity by its launcher (which
   * needs the key to reconnect instead of spawning a duplicate), so a
   * target-keyed list drops it for a reason the user never chose.
   *
   * Only the list the dropdown offers — and the delete / clear-all that act on
   * exactly what it shows — moves. Which session the panel BINDS to, and the
   * target new sessions are created with, stay target-scoped. Entity-scoped
   * callers (a doc chat, an agent chat) leave this unset and are unchanged:
   * there, "the chats of this entity" is precisely the right list.
   */
  historyProjectId?: string | null;
  /** Header label inside the history dropdown. Defaults to "Past executions". */
  pastSessionsLabel?: string;
  /** Empty-state text shown inside the history dropdown. Defaults to "No past executions". */
  noPastSessionsLabel?: string;
  /** Empty-state body shown when no process exists yet. */
  emptyStateText?: string;
  /** Optional header label rendered above the panel (e.g. "SubAgent execution"). Hidden when omitted. */
  headerLabel?: string;
  /**
   * Optional content rendered on the LEFT of the header action row. The
   * function form receives the panel's session actions so the slot can host
   * the new-session control itself (Vibe's "+ New" pill); when a function is
   * passed the built-in new-session icon button is hidden — one affordance,
   * not two.
   */
  leadingSlot?: React.ReactNode | ((actions: { startNewSession: () => void }) => React.ReactNode);
  /** Host rows rendered at the bottom of the settings popover (Vibe's "Vibe mode"). */
  settingsActions?: React.ReactNode;
  /** Placeholder for the composer textbox. Defaults to "Ask about this doc…". */
  placeholder?: string;
  /**
   * Opt-in composer file attachments (a "+" picker and chips).
   * Picked files upload into the process input dir at send time and ride
   * along on the prompt as path-reference lines — the same convention as
   * image paste. Off by default so other panel surfaces are unchanged.
   */
  allowAttachments?: boolean;
  /** Show the process Asset Manager control. */
  showAssetManager?: boolean;
  /** Show the project selector inside Settings. */
  showProjectSetting?: boolean;
  /** Show the launching agent in the settings popover (Vibe). */
  showAgentSetting?: boolean;
  /**
   * Render TOOL_CALL/TOOL_RESULT/REASONING/STATUS/ERROR events as compact
   * "dense" rows between text messages, with an expand toggle that reveals
   * the full payload. Default false — the asset-editor surfaces (Skill,
   * SubAgent, Trigger, …) intentionally stay text-only. The floating Flowpad
   * Assistant chat opts in.
   */
  dense?: boolean;
  /**
   * Override the project that newly-spawned processes are tagged with and
   * the workdir they run in. Defaults to the user's currently-active project
   * (`useProject()`). The floating Flowpad Assistant chat passes the
   * Flowpad-Assistant project here so its workdir, project_id, and the
   * settings popover's asset-manager all scope to the assistant project,
   * not whatever the user happens to be looking at.
   */
  defaultProjectId?: string | null;
  defaultWorkdir?: string | null;
  /** Default model/tier for newly-created processes. Existing processes read
   * their model from `cli_config.model`. */
  defaultModel?: string | null;
  /** Default worker/vendor for newly-created processes. */
  defaultWorkerType?: WorkerType | null;
  /** Rendered first among the composer's own controls, for the session on screen. */
  composerLeadingSlot?: (process: AgenticProcess) => React.ReactNode;
  /** Optional model control for surfaces that expose model selection. */
  modelSelectSlot?: (args: {
    value: string | null;
    disabled: boolean;
    onChange: (value: string | null) => void | Promise<void>;
    activeProcess: AgenticProcess | null;
  }) => React.ReactNode;
  /** Optional worker control for surfaces that expose worker selection. */
  workerSelectSlot?: (args: {
    value: WorkerType | null;
    disabled: boolean;
    onChange: (value: WorkerType) => void | Promise<void>;
    activeProcess: AgenticProcess | null;
  }) => React.ReactNode;
  /** Active worker changes require host-specific behavior, e.g. Vibe starts a
   * fresh chat instead of mutating the current worker. */
  onActiveWorkerChange?: (args: {
    workerType: WorkerType;
    activeProcess: AgenticProcess;
    projectId: string | null;
    workdir: string | null | undefined;
  }) => void | Promise<void>;
  /**
   * EXPERIMENT: chat transport. Selects how the process is created; both call
   * the same `prompt()`, which the backend routes by the process's `visible`
   * flag.
   * - 'print' (default): headless print-mode process (visible=false); FlowData
   *   streamed from the worker's stream-json stdout.
   * - 'pty-poll': PTY-interactive worker (visible=true); FlowData derived
   *   server-side by polling the session transcript for new entries; the
   *   stream closes on transcript inactivity.
   */
  transport?: 'print' | 'pty-poll';
  /**
   * Imperative prompt injection from the host surface (e.g. the transcript
   * toolbar's Run/Rerun/Refresh-analysis buttons). When `nonce` changes the
   * panel sends `text` exactly as if the user typed it. `newSession: true`
   * bypasses the current process so the send lazy-creates a fresh one — one
   * process per run, so each run is its own history entry.
   */
  autoPrompt?: { text: string; nonce: number; newSession?: boolean; files?: File[] } | null;
  /**
   * Extra context prepended to the NEXT user prompt (e.g. an element the user
   * selected on a previewed web app). Rendered as a dismissible chip above the
   * composer; `text` is prepended to whatever the user types, then
   * `onPromptContextConsumed` fires so the host can clear it. Null = none.
   */
  promptContext?: { label: string; text: string } | null;
  onPromptContextConsumed?: () => void;
  /** Called when the history picker chooses a concrete process. Hosts whose
   * process identity is URL-bound use this to navigate/rebind the workspace. */
  onProcessSelected?: (processId: string) => void;
  /**
   * Seed the picker to a SPECIFIC process instead of the "latest-wins" default.
   * Used when the panel must stay bound to one session across target-URL changes
   * (the vibe workspace: the side chat keeps the parent process while the user
   * navigates its child tabs). The picker stays fully functional afterward.
   */
  initialProcessId?: string | null;
  /**
   * Host-owned hard gate on the composer, OR-ed with the panel's own
   * "has a target" check. For hosts whose process identity is URL-bound, there
   * is a window where the pane is still bound to the PREVIOUS process while the
   * next one is being created — anything typed and sent in it lands in the old
   * session (FLOWPAD-2045). Such a host holds the composer shut for the
   * duration. Not for turn-busy: a busy turn still accepts input (it enqueues).
   */
  composerDisabled?: boolean;
  /**
   * Narrows the panel to ONE context among the target's processes: only
   * processes whose `context_key` equals it are picked, and a new process is
   * stamped with it. The Flowpad Assistant keeps one chat per dock context this
   * way. The history dropdown still offers every process of the target.
   * `undefined` = no narrowing (every other host).
   */
  contextKey?: string;
  /** Extra creation context merged into the lazy `createProcess` call (e.g. the
   *  `instructions` describing the context a chat was opened on). */
  processContext?: Pick<AgenticContext, 'instructions' | 'contextData'>;
  /**
   * One line at the foot of a page: this node (an icon), then the composer. No header row; the conversation
   * opens above the line once there is one.
   */
  docked?: React.ReactNode;
  /** Runs before every send, queued ones too, once the process exists: the host's moment to tell it what is on
   *  screen. A failure stops the send. */
  beforeSend?: (process: AgenticProcess) => Promise<void>;
}

/**
 * Compact execution panel attached to an arbitrary host entity (markdown file,
 * trigger, …); drives a single AgenticProcess keyed by `target`.
 *
 * Process lifecycle:
 *   - Queries AgenticProcess by `target_typeid_str === target`.
 *   - If a process already exists, reuse it (session persistence survives reloads).
 *   - If none, create one lazily on the first send via `computeNode.createProcess({
 *       targetVfsPath, outputFormat: "stream-json" })`. Print-mode processes
 *     don't spawn a PTY, so no `start({headless})` needed.
 *   - Every send invokes `process.prompt(text)` which POSTs to the streaming
 *     `prompt` action on AgenticProcess; FlowData flows into `process.flowDataStream`
 *     and renders via `useProcessStream`.
 */
export function EntityExecutionPanel({
  target,
  processType,
  className,
  createProcess,
  deploymentId,
  linkSurface,
  onProcessCreated,
  cursorLine,
  settingsLabel = 'Settings',
  newSessionLabel = 'New execution',
  historyLabel = 'Execution history',
  historyTriggerLabel,
  historyOnLeft = false,
  afterHistorySlot,
  historyProjectId = null,
  pastSessionsLabel = 'Past executions',
  noPastSessionsLabel = 'No past executions',
  emptyStateText = 'Ask about this document. The conversation will persist.',
  headerLabel,
  leadingSlot,
  settingsActions,
  placeholder,
  allowAttachments = false,
  showAssetManager = true,
  showProjectSetting = true,
  showAgentSetting = false,
  dense = false,
  defaultProjectId,
  defaultWorkdir,
  defaultModel,
  defaultWorkerType,
  composerLeadingSlot,
  modelSelectSlot,
  workerSelectSlot,
  onActiveWorkerChange,
  transport = 'print',
  autoPrompt,
  promptContext,
  onPromptContextConsumed,
  onProcessSelected,
  initialProcessId,
  composerDisabled = false,
  contextKey,
  processContext,
  docked,
  beforeSend,
}: EntityExecutionPanelProps) {
  const { t } = useLingui();
  const capabilityDefaultWorkerType = useDefaultWorkerType();
  const resolvedDefaultWorkerType = defaultWorkerType ?? capabilityDefaultWorkerType;
  const targetStr = target ?? '';

  // 1. Pull all processes attached to this target; sort newest-first for picker + auto-select.
  const { processes, isLoading: listLoading } = useProcessesForTarget(targetStr, {
    processType,
    deploymentId,
  });
  const targetProcesses = useMemo(() => byRecency(processes), [processes]);
  // What this panel binds to: the whole target, or one context of it.
  const sortedProcesses = useMemo(
    () => (contextKey === undefined ? targetProcesses : targetProcesses.filter((p) => p.context_key === contextKey)),
    [targetProcesses, contextKey],
  );

  // 1b. The pool the HISTORY dropdown draws from. Same set by default; a
  //     project-level composer opts into the project's conversational sessions
  //     via `historyProjectId` (see the prop docs). Kept separate from
  //     `sortedProcesses` on purpose: that one decides which session this panel
  //     binds to and what target a new one is stamped with, and neither may
  //     widen to the project.
  const { processes: projectProcesses } = useProcessesForProject(historyProjectId, {
    enabled: !!historyProjectId,
  });
  const sortedHistorySource = useMemo(
    () => (historyProjectId ? byRecency(projectProcesses) : targetProcesses),
    [historyProjectId, projectProcesses, targetProcesses],
  );

  // Worker-history join — same backend action that powers the terminal's
  // full HistoryModal. The dropdown rows merge each AgenticProcess with its
  // matching entry to display the rich info (subject, project, branch, msg
  // count, worker icon) instead of bare ids and timestamps.
  // A metadata JOIN, not a rendered list: `selectHistoryProcesses` needs every row
  // to tell "empty" from "outside this 30-row window".
  // Worker-history walks the local transcript corpora, so do not pay for it on
  // every panel mount when its only consumer is still closed. Once requested,
  // keep it enabled across later closes so reopening uses the same query state.
  const [historyRequested, setHistoryRequested] = useState(false);
  const { entries: workerHistoryEntries } = useWorkerHistory(30, {
    enabled: historyRequested,
    includeEmpty: true,
  });
  const workerHistoryByProcessId = useMemo(() => {
    const map = new Map<string, WorkerHistoryEntry>();
    for (const entry of workerHistoryEntries) {
      if (entry.agentic_process_id) map.set(entry.agentic_process_id, entry);
    }
    return map;
  }, [workerHistoryEntries]);

  // 2. User-selected process overrides the default "latest-wins" pick. `null` means auto-latest
  //    or, when combined with startNewSession(), a fresh one on the next send.
  const [selectedProcessId, setSelectedProcessId] = useState<string | null>(initialProcessId ?? null);
  const [forceNew, setForceNew] = useState(false);
  // `setForceNew(true)` is intentionally rendered state, but a user can click
  // New and submit in the same browser task before React commits that render.
  // Keep the creation intent in a ref as well so the send handler observes it
  // synchronously and never reuses the session the user just left.
  const forceNewRef = useRef(false);

  // When target changes (navigating between files), reset picker state — but
  // seed back to `initialProcessId` when the host pins a session (vibe keeps the
  // parent process bound while the user browses its child tabs).
  useEffect(() => {
    setSelectedProcessId(initialProcessId ?? null);
    setForceNew(false);
    forceNewRef.current = false;
  }, [targetStr, initialProcessId]);

  const pickedProcess: AgenticProcess | null = useMemo(() => {
    if (forceNew) return null;
    if (selectedProcessId) return sortedProcesses.find((p) => p.id === selectedProcessId) ?? null;
    return sortedProcesses[0] ?? null;
  }, [forceNew, selectedProcessId, sortedProcesses]);

  // 3. Resolve the full AgenticProcess entity (watched; query result may be partial).
  const effectiveProcessId = selectedProcessId ?? pickedProcess?.id ?? null;
  const processTypeId = useMemo(
    () => (effectiveProcessId ? new TypeId(AgenticProcess.type, effectiveProcessId) : null),
    [effectiveProcessId],
  );
  const { data: resolvedProcess } = useEntity<AgenticProcess>(processTypeId, {
    watch: true,
    enabled: !!processTypeId,
  });

  // 4. Creation guard — a locally-spawned process survives until the query picks it up.
  //    Rather than setState'ing selectedProcessId/forceNew from an effect once the
  //    query catches up (which cascades into a re-render chain), derive both
  //    effective values directly. localProcess is reset only by the user-driven
  //    callbacks below (startNewSession / selectSession) — no effect-driven cleanup,
  //    which previously fired a setState during another EntityExecutionPanel render
  //    and tripped React's "cannot update while rendering" warning.
  const createInFlightRef = useRef(false);
  const [localProcess, setLocalProcess] = useState<AgenticProcess | null>(null);
  const resolvedMatchesLocal = !!(localProcess && resolvedProcess?.id === localProcess.id);

  const activeProcess: AgenticProcess | null =
    forceNew && !resolvedMatchesLocal ? localProcess : (resolvedProcess ?? localProcess);

  // Rows the dropdown OFFERS. NOT `sortedHistorySource`: that also drives
  // clear-all and delete, which must keep seeing every process (empties
  // included — you can still clear what the list hides).
  const historyProcesses = useMemo(
    () => selectHistoryProcesses(sortedHistorySource, workerHistoryByProcessId, activeProcess?.id ?? null),
    [sortedHistorySource, workerHistoryByProcessId, activeProcess?.id],
  );
  // The Agent this process runs AS — signs its assistant turns. Cache-first,
  // live (a rename / new avatar repaints); null for a plain session.
  const launchingAgent = useLaunchingAgent(activeProcess);

  // Hydrate history on first resolution. Per AgenticProcess.loadHistory, safe to
  // call repeatedly — internally guarded by `_historyLoaded`.
  useEffect(() => {
    if (!activeProcess) return;
    void activeProcess.loadHistory().catch((err) => {
      console.error('[EntityExecutionPanel] loadHistory failed', err);
    });
  }, [activeProcess]);

  // Stream ingestion — FlowStreamProcessor (inside AgenticProcess.prompt) appends
  // to flowDataStream; our local hook subscribes to its 'data' event.
  const items = useAgenticProcessStream(activeProcess);

  // Image paste and file drop — upload to the process's input dir and return
  // one reference line per file (inserted at the caret, ridden along on the next
  // send). Same behaviour as the interactive terminal's chat composer. The input
  // dir is resolved lazily on use (not on mount) so this shared chat surface
  // doesn't fire a per-mount GET for a rarely-used feature. Before the first send
  // there is no process to upload into: with attachments on, a file is then a chip
  // sent with the text.
  const activeProcessId = activeProcess?.id;
  const attachFiles = useMemo(
    () => (activeProcessId ? (files: File[]) => uploadFilesToProcessInputDir(activeProcessId, files) : undefined),
    [activeProcessId],
  );
  const { subagents, selected, select, dismiss, backgroundWork } = useSubagents(items, activeProcess);
  const messages = useMemo(() => {
    return items.filter((d) => {
      if (ownerOf(d)) return false;
      const t: string = d.elementType;
      return t === FlowElementTypes.USER_MESSAGE || t === FlowElementTypes.CHAT || t === FlowElementTypes.TEXT;
    });
  }, [items]);
  // Dense layout: keep the same filtered messages but interleave them with
  // grouped non-text events (tool calls, reasoning, status, errors) rendered
  // as expandable summary rows. See `groupTurnEvents` for the partitioning
  // rules.
  // `useTurnGroups` is incremental and identity-stable across live appends
  // (QA D10); hooks can't be conditional, so it always runs and the non-dense
  // layout just ignores the (cheap, O(delta)) result.
  const groupedItems = useTurnGroups(items);
  const turnGroups = dense ? groupedItems : EMPTY_TURN_GROUPS;

  // Dense (chat) mode: a live "agent is working" footer — the SAME dots +
  // elapsed-clock line the interactive chat pane shows (ChatActivityLine),
  // plus a live event-counter chip. While a turn is in flight the CURRENT
  // turn's dense events are surfaced in that chip (its number climbs on each
  // new flow-data event; click opens the per-event list) instead of inline, so
  // the chat stays message-clean. Past turns keep their own inline collapsed
  // ToolEntryRow lists.
  const activity = useTurnActivity(dense ? activeProcess : null);
  // Render a turn this panel did not start (a worker-driven turn, or one
  // already running when the workspace opened). No-op unless such a turn is
  // live — see useObservedTurn.
  useObservedTurn(activeProcess);
  const { inlineGroups, liveEvents } = useMemo(
    () => splitLiveGroup(turnGroups, dense && activity.active),
    [dense, activity.active, turnGroups],
  );

  // 4. Project workdir + id (lazy-create inputs). Caller-supplied defaults
  // take precedence so surfaces like the floating Flowpad Assistant chat can
  // pin the process to a specific project (Flowpad Assistant) instead of
  // following the user's active project (e.g. `local`).
  const { project: activeProject } = useProject();
  const effectiveProjectId = defaultProjectId !== undefined ? defaultProjectId : (activeProject?.id ?? null);
  const effectiveWorkdir =
    defaultWorkdir !== undefined ? defaultWorkdir : (activeProject?.fs_storage_mount_path ?? undefined);

  // 5. In-flight tracking for the send button gate — scoped to the process the
  // send belongs to. "+ New" rebinds this same panel to a fresh process while the
  // previous one's `prompt()` may still be streaming; a panel-wide flag made the
  // new chat's first send look mid-turn, so it was queued and never echoed
  // (FLOWPAD-2417).
  const [sendingFor, setSendingFor] = useState<string | null>(null);
  const sending = sendingFor !== null && sendingFor === (activeProcess?.id ?? CREATING_PROCESS);

  // Prompt history (ArrowUp/Down browsing in the composer). Seeded from the
  // loaded transcript's user messages so "1 up = last prompt" survives
  // reloads, then extended live by every send/enqueue. Keyed on the USER-
  // message count (not `messages` identity, which churns on every streamed
  // chunk) so the strip/dedup work only runs when a prompt is actually added.
  const inputHistory = useInputHistory();
  const userMessageCount = useMemo(() => messages.reduce((n, m) => n + (isUserMessage(m) ? 1 : 0), 0), [messages]);
  useEffect(() => {
    inputHistory.seed(
      messages
        .filter(isUserMessage)
        .map((m) => String(m.content ?? '').trim())
        // Strip vendor-synthetic interrupt records (claude's "[Request
        // interrupted by user…]" tool_result rows render as user messages —
        // sometimes merged onto the next typed prompt) so history holds only
        // what the user actually typed.
        .map((text) => text.replace(/^(\[Request interrupted[^\]]*\]\s*)+/, '').trim())
        .filter(Boolean),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inputHistory, userMessageCount, activeProcess?.id]);

  // Pre-first-send settings — applied at lazy-create time.
  const [pendingAttachedRefs, setPendingAttachedRefs] = useState<string[]>([]);
  const [pendingProjectId, setPendingProjectId] = useState<string | null>(null);
  const [pendingModel, setPendingModel] = useState<string | null>(defaultModel ?? null);
  const [pendingWorkerType, setPendingWorkerType] = useState<WorkerType | null>(null);
  const [modelSavePending, setModelSavePending] = useState(false);

  const activeModelValue = (activeProcess?.cli_config as Record<string, unknown> | undefined)?.model;
  const activeModel = typeof activeModelValue === 'string' && activeModelValue ? activeModelValue : null;
  const effectiveModel = activeProcess ? activeModel : pendingModel;
  const effectiveWorkerType = activeProcess
    ? normalizeWorkerType(activeProcess.worker_type)
    : (pendingWorkerType ?? resolvedDefaultWorkerType);

  const handleModelChange = useCallback(
    async (model: string | null) => {
      if (!activeProcess) {
        setPendingModel(model);
        return;
      }
      if (modelSavePending) return;

      const previous = activeProcess.cli_config ?? {};
      const next = { ...previous };
      if (model) next.model = model;
      else delete next.model;
      activeProcess.cli_config = next;
      setModelSavePending(true);
      try {
        await activeProcess.save();
      } catch (err) {
        activeProcess.cli_config = previous;
        console.error('[EntityExecutionPanel] model save failed', err);
        notify.error({ title: t`Model not saved`, message: err instanceof Error ? err.message : String(err) });
      } finally {
        setModelSavePending(false);
      }
    },
    [activeProcess, modelSavePending, t],
  );

  const handleWorkerChange = useCallback(
    async (workerType: WorkerType) => {
      if (activeProcess) {
        const currentWorker = normalizeWorkerType(activeProcess.worker_type);
        if (workerType === currentWorker) return;
        await onActiveWorkerChange?.({
          workerType,
          activeProcess,
          projectId: activeProcess.project_id ?? effectiveProjectId,
          workdir: effectiveWorkdir,
        });
        return;
      }
      if (workerType !== effectiveWorkerType) setPendingModel(null);
      setPendingWorkerType(workerType);
    },
    [activeProcess, effectiveWorkerType, effectiveProjectId, effectiveWorkdir, onActiveWorkerChange],
  );

  const startNewSession = useCallback(() => {
    forceNewRef.current = true;
    setSelectedProcessId(null);
    setLocalProcess(null);
    setForceNew(true);
    setPendingAttachedRefs([]);
    setPendingProjectId(null);
    setPendingModel(defaultModel ?? null);
    setPendingWorkerType(effectiveWorkerType ?? resolvedDefaultWorkerType);
  }, [defaultModel, effectiveWorkerType, resolvedDefaultWorkerType]);

  const selectSession = useCallback(
    (processId: string) => {
      forceNewRef.current = false;
      setSelectedProcessId(processId);
      setLocalProcess(null);
      setForceNew(false);
      onProcessSelected?.(processId);
    },
    [onProcessSelected],
  );

  // `pendingAttachedRefs` is still consumed when the process is created (it is
  // attached ref-by-ref in `handleSend`); what went away is the UI that used to
  // fill it — the asset manager is a read-only board now, not a picker.

  const scrollRef = useRef<AutoScrollContainerHandle>(null);
  const handleSend = useCallback(
    async (text: string, opts?: { forceNewProcess?: boolean; files?: File[] }) => {
      if (!targetStr) return;
      // The reader's own message always brings them back to the latest line.
      scrollRef.current?.scrollToBottom();
      if (text) inputHistory.addToHistory(text);
      const mustCreateNew = opts?.forceNewProcess === true || forceNewRef.current;

      // The full prompt for this turn: host-supplied context first (consumed
      // after the send so it doesn't leak into later prompts), then the typed
      // text, then one path-reference line per composer attachment — uploaded
      // here because it needs a live process id (i.e. AFTER lazy-create). An
      // upload failure throws and aborts the send: silently dropping the files
      // the user attached would be worse than a retriable error.
      const compose = async (proc: AgenticProcess): Promise<string> => {
        await beforeSend?.(proc);
        return appendUploadedFileRefs(proc.id, promptContext ? `${promptContext.text}\n\n${text}` : text, opts?.files);
      };

      // Mid-turn sends ENQUEUE instead of racing a second turn: the backend
      // owns the queue and auto-drains it as the worker frees up (the composer
      // stays usable while busy; the queue chip shows the pending count).
      const sendKey = mustCreateNew || !activeProcess ? CREATING_PROCESS : activeProcess.id;
      const sendingHere = sendingFor === sendKey;
      const turnBusy = !!activeProcess && isWorking(activeProcess.status);
      if (!mustCreateNew && activeProcess && (turnBusy || sendingHere)) {
        try {
          await activeProcess.enqueue(await compose(activeProcess));
          if (promptContext) onPromptContextConsumed?.();
        } catch (err) {
          console.error('[EntityExecutionPanel] enqueue failed', err);
          notify.error({ title: t`Message not queued`, message: err instanceof Error ? err.message : String(err) });
        }
        return;
      }

      if (sendingHere) return;
      setSendingFor(sendKey);
      let sentFor = sendKey;
      try {
        let proc = mustCreateNew ? null : activeProcess;
        const isPtyPoll = transport === 'pty-poll';

        // Lazy-create on first send.
        if (!proc) {
          if (selectedProcessId && !mustCreateNew) {
            // The URL selects a process that hasn't bound yet. Creating a second
            // process would orphan the selected one, but a silent return loses
            // the send with no feedback — tell the user to retry once bound.
            notify.error({
              title: t`Message not sent`,
              message: t`The session is still connecting — try again in a moment.`,
            });
            return;
          }
          if (createInFlightRef.current) return;
          createInFlightRef.current = true;
          try {
            let newProcess: AgenticProcess;
            if (createProcess) {
              newProcess = await createProcess();
            } else {
              const computeNode = await ComputeNode.getById('@local');
              if (!computeNode) throw new Error('No local compute node');
              newProcess = await computeNode.createProcess(
                {
                  workdir: effectiveWorkdir ?? undefined,
                  projectId: pendingProjectId ?? effectiveProjectId ?? undefined,
                  targetVfsPath: targetStr,
                  processType,
                  ...(contextKey !== undefined ? { contextKey } : {}),
                  ...processContext,
                  ...(effectiveModel ? { model: effectiveModel } : {}),
                  ...(effectiveWorkerType ? { workerType: effectiveWorkerType } : {}),
                  // pty-poll: interactive PTY worker, no stream-json print mode.
                  ...(isPtyPoll ? {} : { outputFormat: 'stream-json' }),
                },
                // pty-poll: spawn the interactive PTY right away (visible=true
                // auto-start) so the first prompt() lands on a live worker.
                // print: declare the headless transport (pty_mode=false) — the
                // backend defaults pty_mode to true when omitted, which would put
                // the print-mode chat on a PTY worker.
                isPtyPoll ? { visible: true } : { pty_mode: false },
              );
            }
            if (onProcessCreated) await onProcessCreated(newProcess);
            for (const ref of pendingAttachedRefs) {
              try {
                await newProcess.embeddedAssets.attach(ref);
              } catch (err) {
                console.error('[EntityExecutionPanel] attach on create failed', ref, err);
              }
            }
            setLocalProcess(newProcess);
            forceNewRef.current = false;
            proc = newProcess;
            sentFor = newProcess.id;
            setSendingFor(sentFor);
          } finally {
            createInFlightRef.current = false;
          }
        }

        if (!proc) throw new Error('process creation failed');

        // One method, both transports: the backend's prompt action routes by the
        // process's `visible` flag (PTY-transcript poll vs print-mode stream).
        await proc.prompt(await compose(proc));
        if (promptContext) onPromptContextConsumed?.();
      } catch (err) {
        console.error('[EntityExecutionPanel] prompt failed', err);
        notify.error({ title: t`Message not sent`, message: err instanceof Error ? err.message : String(err) });
      } finally {
        // Another process's send may have started meanwhile — leave its flag alone.
        setSendingFor((current) => (current === sentFor ? null : current));
      }
    },
    [
      activeProcess,
      createProcess,
      sendingFor,
      targetStr,
      effectiveProjectId,
      effectiveWorkdir,
      effectiveModel,
      effectiveWorkerType,
      onProcessCreated,
      pendingProjectId,
      pendingAttachedRefs,
      processType,
      transport,
      promptContext,
      onPromptContextConsumed,
      selectedProcessId,
      inputHistory,
      contextKey,
      processContext,
      beforeSend,
      t,
    ],
  );

  // Stable adapter between the composer's (text, files) shape and handleSend's
  // options bag — an inline arrow here would invalidate the composer's
  // callbacks on every streamed-item render.
  const handleComposerSend = useCallback(
    (text: string, files?: File[]) => handleSend(text, files?.length ? { files } : undefined),
    [handleSend],
  );

  const handleStop = useCallback(async () => {
    if (!activeProcess) return;
    try {
      await activeProcess.interruptTurn();
    } catch (err) {
      console.error('[EntityExecutionPanel] interrupt failed', err);
      notify.error({ title: t`Could not stop`, message: err instanceof Error ? err.message : String(err) });
    }
  }, [activeProcess, t]);

  // Host-injected prompt (Run/Rerun/Refresh analysis). Nonce-gated so the
  // same object can sit in props without re-firing on unrelated renders.
  const lastAutoNonceRef = useRef<number | null>(null);
  useEffect(() => {
    if (!autoPrompt || autoPrompt.nonce === lastAutoNonceRef.current) return;
    lastAutoNonceRef.current = autoPrompt.nonce;
    if (autoPrompt.newSession) startNewSession();
    void handleSend(autoPrompt.text, { forceNewProcess: autoPrompt.newSession, files: autoPrompt.files });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPrompt?.nonce]);

  // A doc comment's "Open in chat" puts the moment it links to on the URL (`?t=`):
  // open at that message, once per moment, instead of following the live edge.
  const focusAt = useCurrentDock()?.transcriptTimestamp ?? null;
  const anchorIndex = useMemo(() => nearestGroup(inlineGroups, focusAt), [inlineGroups, focusAt]);
  useEffect(() => {
    if (anchorIndex !== null) return;
    scrollRef.current?.follow();
    // In dense mode new tool events (and the appearing activity footer) don't
    // bump messages.length — track the group count + active edge too.
  }, [messages.length, turnGroups.length, activity.active, anchorIndex]);
  useEffect(() => {
    if (anchorIndex === null) return;
    document.querySelector('[data-chat-anchor]')?.scrollIntoView({ block: 'start' });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per focused moment
  }, [focusAt, anchorIndex !== null]);

  const showEmptyState = !activeProcess && !listLoading && !sending;

  // ── Past-chats deletion ────────────────────────────────────────────────────
  // Two flows share a single ConfirmDialog: per-row trash (kind='one') and the
  // top-of-list "Clear all" (kind='all'). The dialog stages the action; on
  // confirm we call AgenticProcess.delete() which fires DELETE on the entity
  // and the data-manager's WS handler removes it from `useEntitiesQuery`
  // results — the dropdown rerenders without the deleted rows automatically.
  // If the deleted process is the active session, we also clear `selectedProcessId`
  // and `localProcess` so the panel falls back to the latest remaining one.
  const [pendingDelete, setPendingDelete] = useState<
    null | { kind: 'one'; id: string; title: string } | { kind: 'all'; count: number }
  >(null);

  const handleDeleteOne = useCallback((id: string, title: string) => {
    setPendingDelete({ kind: 'one', id, title });
  }, []);

  const handleClearAll = useCallback(() => {
    setPendingDelete({ kind: 'all', count: sortedHistorySource.length });
  }, [sortedHistorySource.length]);

  const performDelete = useCallback(async () => {
    if (!pendingDelete) return;
    const idsToDelete =
      pendingDelete.kind === 'one'
        ? [pendingDelete.id]
        : sortedHistorySource.map((p) => p.id).filter((id): id is string => !!id);

    // Clear active picks that point at to-be-deleted ids so the panel doesn't
    // try to render a process that no longer exists between the WS deletion
    // event and the next query refresh.
    if (idsToDelete.includes(selectedProcessId ?? '')) setSelectedProcessId(null);
    if (idsToDelete.includes(localProcess?.id ?? '')) setLocalProcess(null);
    if (pendingDelete.kind === 'all') setForceNew(false);

    for (const id of idsToDelete) {
      // Resolved from the SAME pool the row was offered from — a project-scoped
      // row is absent from `sortedProcesses`, and looking it up there would make
      // its trash button a silent no-op.
      const proc = sortedHistorySource.find((p) => p.id === id);
      if (!proc) continue;
      try {
        await proc.delete();
      } catch (err) {
        console.error('[EntityExecutionPanel] delete failed for', id, err);
      }
    }
  }, [pendingDelete, sortedHistorySource, selectedProcessId, localProcess?.id]);

  // Headless AND PTY turns now broadcast their worker-status transitions
  // mid-turn (the backend removed the INITIALIZING pin), so the reactive
  // `activeProcess` entity carries live status — no flowDataStream derivation
  // needed. `activeProcess` is a `StatusBearingProcess` (status + workerStatus).
  const indicatorProcess: StatusBearingProcess | null = activeProcess;

  // The backend's turn-in-flight `busy` boolean (serialized alongside
  // `status`; read via `isWorking`) drives the Stop button and routes mid-turn
  // sends to the queue. The composer itself stays USABLE while busy — typing
  // + Enter enqueues (handleSend's turn-busy branch) instead of being locked
  // out, so the only hard gates are having a target at all and the host's own
  // `composerDisabled` (a session swap in flight — see the prop's docs).
  const busy = !!indicatorProcess && isWorking(indicatorProcess.status);
  const sendDisabled = !targetStr || composerDisabled;
  const modelSettingsNode = modelSelectSlot?.({
    value: effectiveModel,
    disabled: !targetStr || sending || busy || modelSavePending,
    onChange: handleModelChange,
    activeProcess,
  });
  // A live session changes worker only through the host's own switch flow; a host
  // without one keeps the worker it started with rather than offering a picker that
  // does nothing.
  const workerLocked = !!activeProcess && !onActiveWorkerChange;
  const workerSettingsNode = workerSelectSlot?.({
    value: effectiveWorkerType,
    disabled: !targetStr || sending || busy || workerLocked,
    onChange: handleWorkerChange,
    activeProcess,
  });

  // While the dense chat's live activity footer is showing (dots + phase label
  // + elapsed clock), it already carries the "working" signal — suppress the
  // composer's duplicate status indicator so a turn isn't announced twice (the
  // "two dots" look). The composer slot still shows resting states (Complete /
  // Idle / asked-you-a-question) once the footer disappears.
  const statusSlot =
    indicatorProcess && !(dense && activity.active) ? (
      <span
        title={getStatusLabel(indicatorProcess)}
        className="flex items-center"
        data-testid="entity-execution-status"
      >
        <ProcessStatusIndicator process={indicatorProcess} showLabel size="sm" className="px-1 text-muted-foreground" />
      </span>
    ) : null;

  // Docked, an idle panel is its one line.
  const streamOpen = !docked || sending || busy || activity.active || items.length > 0;

  return (
    <FileDropZone
      className={cn('flex min-h-0 flex-col bg-background', !docked && 'h-full', className)}
      data-testid="entity-execution-panel"
    >
      {headerLabel && (
        <div
          className="flex-shrink-0 border-b px-2 py-1 text-[11px] font-medium uppercase tracking-wider text-muted-foreground"
          data-testid="entity-execution-header-label"
        >
          {headerLabel}
        </div>
      )}
      {!docked && <ExecutionHistoryHeader
        processes={historyProcesses}
        workerHistoryByProcessId={workerHistoryByProcessId}
        activeId={activeProcess?.id ?? null}
        onNewSession={typeof leadingSlot === 'function' ? null : startNewSession}
        onPickSession={selectSession}
        onDeleteSession={handleDeleteOne}
        onClearAll={handleClearAll}
        cursorLine={cursorLine ?? null}
        leadingSlot={typeof leadingSlot === 'function' ? leadingSlot({ startNewSession }) : leadingSlot}
        newSessionLabel={newSessionLabel}
        historyLabel={historyLabel}
        historyTriggerLabel={historyTriggerLabel}
        historyOnLeft={historyOnLeft}
        onHistoryOpen={() => setHistoryRequested(true)}
        afterHistorySlot={
          typeof afterHistorySlot === 'function' ? afterHistorySlot({ activeProcess }) : afterHistorySlot
        }
        pastSessionsLabel={pastSessionsLabel}
        noPastSessionsLabel={noPastSessionsLabel}
        settingsSlot={
          <>
            {showAssetManager && <AssetManagerButton process={activeProcess} />}
            <ExecutionSettingsPopover
              activeProcess={activeProcess}
              projectId={
                activeProcess ? (activeProcess.project_id ?? null) : (pendingProjectId ?? effectiveProjectId ?? null)
              }
              onProjectChange={setPendingProjectId}
              showProject={showProjectSetting}
              agent={showAgentSetting ? launchingAgent : null}
              modelControl={modelSettingsNode}
              workerControl={workerSettingsNode}
              actions={settingsActions}
              trigger={
                <button
                  type="button"
                  title={settingsLabel}
                  className="flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
                  data-testid="entity-execution-settings"
                >
                  <Settings className="h-3.5 w-3.5" />
                </button>
              }
            />
          </>
        }
      />}
      <LinkScope process={activeProcess} surface={linkSurface}>
        {streamOpen && <AutoScrollContainer
          ref={scrollRef}
          className={cn('flex-1 overflow-y-auto', docked && '!py-1')}
          rootClassName={docked ? 'h-52 max-h-[40vh] flex-none border-b text-sm [&_.leading-7]:text-sm [&_.leading-7]:leading-6' : undefined}
          data-testid={docked ? 'docked-stream' : undefined}
        >
          {showEmptyState && <div className="p-3 text-sm text-muted-foreground">{emptyStateText}</div>}
          {activeProcess && <EarlierHistoryButton process={activeProcess} />}
          {activeProcess && <AgentIntroMessage agent={launchingAgent} />}
          {selected ? (
            <SubagentStream
              items={items}
              agent={selected}
              onBack={() => select(null)}
              runningAs={launchingAgent}
              process={activeProcess}
            />
          ) : dense ? (
            <>
              <TurnGroupsList
                groups={inlineGroups}
                anchorIndex={anchorIndex}
                worker={activeProcess?.worker_type ?? undefined}
                agent={launchingAgent}
                onWorkerChange={workerLocked ? undefined : handleWorkerChange}
                process={activeProcess}
                turnActive={activity.active}
              />
              {activeProcess && (
                <ChatActivityLine process={activeProcess} trailing={<TurnEventChip events={liveEvents} />} />
              )}
            </>
          ) : (
            messages.map((m) => (
              <ExecutionMessage
                key={m.timestamp}
                flowData={m}
                worker={activeProcess?.worker_type ?? undefined}
                agent={launchingAgent}
                isUser={
                  m.elementType === FlowElementTypes.USER_MESSAGE || (m.attributes && m.attributes.role === 'user')
                }
              />
            ))
          )}
        </AutoScrollContainer>}
        {/* A vibe switch held back while the agent works (see SurfaceSwitchWaitNotice). */}
        <SurfaceSwitchWaitNotice processId={activeProcess?.id} />
        {/* Pending interaction: the agent's question as a card with its options
            on a headless worker. On a PTY worker it says a question is waiting
            and opens the terminal (the agent's own picker is blocked there — an
            answer sent from here is rejected and its text is eaten as keystrokes). */}
        <ChatPlanModeProvider process={activeProcess}>
          <PlanInteractionBar items={items} />
        </ChatPlanModeProvider>
      </LinkScope>
      {promptContext && (
        <div className="flex flex-shrink-0 items-center gap-2 px-3 pt-2" data-testid="prompt-context-chip">
          {/* accent/accent-foreground, not primary-on-primary/10: the vibe
              themes set --primary to a saturated blue that fails contrast as
              text on both the near-black dark canvas and the white light one.
              The accent pair is tuned per theme to stay readable. */}
          <span className="inline-flex max-w-full items-center gap-1 truncate rounded-full border border-primary/40 bg-accent px-2 py-0.5 text-xs text-accent-foreground">
            <span className="truncate">{promptContext.label}</span>
            <button
              type="button"
              aria-label={t`Clear selection`}
              className="shrink-0 rounded-full px-0.5 hover:bg-accent-foreground/15"
              onClick={() => onPromptContextConsumed?.()}
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        </div>
      )}
      <SubagentList
        subagents={subagents}
        selectedId={selected?.id ?? null}
        onSelect={select}
        onDismiss={dismiss}
        turnActive={busy || activity.active || backgroundWork}
      />
      <CompactExecutionInput
        onSend={handleComposerSend}
        disabled={sendDisabled}
        running={busy}
        onStop={handleStop}
        statusSlot={docked ? undefined : statusSlot}
        inline={!!docked}
        bare={!!docked}
        placeholder={placeholder}
        onAttachFiles={attachFiles}
        allowAttachments={allowAttachments}
        leadingSlot={
          <div className={cn('flex items-center gap-2', docked && 'h-8 shrink-0')}>
            {docked}
            {activeProcess && composerLeadingSlot?.(activeProcess)}
            <QueueChip process={activeProcess} />
            <BackgroundWorkChip process={activeProcess} />
          </div>
        }
        history={inputHistory}
        animateEnqueue
        // The PROCESS id, which is what makes a draft follow the session across
        // a view-mode switch: vibe renders this panel (pinned via
        // `initialProcessId`) while Standard renders ChatComposerBar, and both
        // are bound to the same process by the dock URL. Keying on the surface
        // instead would give the two composers different scopes and lose the
        // draft at exactly the moment the user swaps modes.
        //
        // It resolves asynchronously, so it starts undefined — CompactExecutionInput
        // carries live text across that first undefined -> id transition rather
        // than clearing it.
        draftScope={activeProcess?.id ?? (contextKey ? `context:${contextKey}` : undefined)}
      />
      <ConfirmDialog
        open={!!pendingDelete}
        onOpenChange={(o) => {
          if (!o) setPendingDelete(null);
        }}
        variant="destructive"
        title={pendingDelete?.kind === 'all' ? t`Clear all past chats?` : t`Delete this chat?`}
        description={
          pendingDelete?.kind === 'all'
            ? t`${pendingDelete.count} chats — their transcripts stay on disk.`
            : pendingDelete?.kind === 'one'
              ? t`"${pendingDelete.title}" — its transcript stays on disk.`
              : ''
        }
        confirmLabel={pendingDelete?.kind === 'all' ? t`Delete all` : t`Delete chat`}
        onConfirm={() => {
          void performDelete();
        }}
      />
    </FileDropZone>
  );
}

// Re-export so outer callers can thread SDK types without a second import.
export type { AgenticProcess, FlowData, TypeId };

function ExecutionHistoryHeader({
  processes,
  workerHistoryByProcessId,
  activeId,
  onNewSession,
  onPickSession,
  onDeleteSession,
  onClearAll,
  cursorLine,
  settingsSlot,
  leadingSlot,
  newSessionLabel,
  historyLabel,
  historyTriggerLabel,
  historyOnLeft,
  onHistoryOpen,
  afterHistorySlot,
  pastSessionsLabel,
  noPastSessionsLabel,
}: {
  processes: AgenticProcess[];
  workerHistoryByProcessId: Map<string, WorkerHistoryEntry>;
  activeId: string | null;
  /** Null hides the built-in new-session icon (the leadingSlot hosts it instead). */
  onNewSession: (() => void) | null;
  onPickSession: (id: string) => void;
  onDeleteSession: (id: string, title: string) => void;
  onClearAll: () => void;
  cursorLine: number | null;
  settingsSlot?: React.ReactNode;
  /** Optional node rendered on the LEFT of the header row (e.g. a title / home button). */
  leadingSlot?: React.ReactNode;
  newSessionLabel: string;
  historyLabel: string;
  /** When set, the history trigger is a labeled pill ("Recent") instead of an icon. */
  historyTriggerLabel?: string;
  /** Render the history trigger on the left (next to leadingSlot). */
  historyOnLeft?: boolean;
  /** Starts the lazy worker-history enrichment when the menu is first opened. */
  onHistoryOpen: () => void;
  /** Optional node rendered right after the left-placed history pill. */
  afterHistorySlot?: React.ReactNode;
  pastSessionsLabel: string;
  noPastSessionsLabel: string;
}) {
  const { t } = useLingui();
  const iconBtn =
    'flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40';
  const pillBtn =
    'inline-flex h-7 flex-shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-border px-2.5 text-xs text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40';

  const historyDropdown = (
    <DropdownMenu onOpenChange={(open) => open && onHistoryOpen()}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          title={historyLabel}
          disabled={processes.length === 0}
          className={historyTriggerLabel ? pillBtn : iconBtn}
          data-testid="entity-execution-history"
        >
          <History className="h-3.5 w-3.5" />
          {historyTriggerLabel && <span>{historyTriggerLabel}</span>}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align={historyOnLeft ? 'start' : 'end'}
        className="w-72"
        data-testid="entity-execution-history-menu"
      >
        <div className="flex items-center justify-between gap-2 px-2 py-1.5">
          <span className="text-[11px] font-medium text-muted-foreground">{pastSessionsLabel}</span>
          {processes.length > 0 && (
            <button
              type="button"
              onClick={(e) => {
                // Stop the click from bubbling into the dropdown (which would
                // try to treat it as an item-select and close the menu before
                // the confirm dialog can mount).
                e.preventDefault();
                e.stopPropagation();
                onClearAll();
              }}
              className="flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
              title={t`Clear all past chats`}
              data-testid="entity-execution-history-clear-all"
            >
              <Trash2 className="h-3 w-3" />
              <Trans>Clear all</Trans>
            </button>
          )}
        </div>
        <DropdownMenuSeparator />
        {processes.length === 0 ? (
          <div className="px-2 py-1.5 text-[11px] text-muted-foreground">{noPastSessionsLabel}</div>
        ) : (
          processes.map((p) => {
            const entry = p.id ? workerHistoryByProcessId.get(p.id) : undefined;
            const title = pickHistoryTitle(p, entry);
            const subline = buildHistorySubline(entry);
            // `updated_date` / `created_date` can come through as either an
            // ISO string or a Date depending on how the entity was hydrated;
            // normalize to ISO so `formatTimeAgoShort` can parse uniformly.
            const lastActiveRaw = entry?.last_active_time ?? p.updated_date ?? p.created_date ?? null;
            const lastActive: string | null =
              lastActiveRaw == null
                ? null
                : typeof lastActiveRaw === 'string'
                  ? lastActiveRaw
                  : lastActiveRaw instanceof Date
                    ? lastActiveRaw.toISOString()
                    : String(lastActiveRaw);
            const isActive = p.id === activeId;
            return (
              <DropdownMenuItem
                key={p.id}
                onSelect={() => p.id && onPickSession(p.id)}
                data-active={isActive ? 'true' : 'false'}
                className="group flex flex-col items-start gap-0.5 pe-1"
              >
                <div className="flex w-full items-center gap-1.5">
                  <HistoryWorkerIcon
                    workerType={entry?.worker_type ?? p.worker_type ?? null}
                    className="h-3 w-3 shrink-0"
                  />
                  <span className="min-w-0 flex-1 truncate text-xs font-medium">{title}</span>
                  <span className="flex-shrink-0 text-[10px] tabular-nums text-muted-foreground">
                    {formatTimeAgoShort(lastActive)}
                  </span>
                  {p.id && (
                    <button
                      type="button"
                      onClick={(e) => {
                        // Block the row's onSelect — clicking the trash
                        // should NOT also load the session into the panel.
                        e.preventDefault();
                        e.stopPropagation();
                        onDeleteSession(p.id, title);
                      }}
                      className="flex h-4 w-4 flex-shrink-0 items-center justify-center rounded text-muted-foreground/40 opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 group-data-[active=true]:opacity-60 pointer-coarse:opacity-100"
                      title={t`Delete chat`}
                      data-testid={`entity-execution-history-delete-${p.id}`}
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </div>
                {(subline || isActive) && (
                  <span className="text-[10px] text-muted-foreground">
                    {subline}
                    {isActive ? `${subline ? ' · ' : ''}current` : ''}
                  </span>
                )}
              </DropdownMenuItem>
            );
          })
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );

  return (
    <div
      className={cn(
        'flex flex-shrink-0 items-center gap-0.5 border-b px-2',
        // A leadingSlot (e.g. Vibe's "New" button) gets a fixed 36px header so it
        // aligns with the display pane's toolbar and gives the pill vertical room;
        // every other consumer keeps the content-sized header.
        leadingSlot ? 'h-9' : 'py-1',
      )}
      data-testid="entity-execution-header"
    >
      {leadingSlot}
      {historyOnLeft && historyDropdown}
      {historyOnLeft && afterHistorySlot}
      {cursorLine != null && (
        <span className="text-[11px] tabular-nums text-muted-foreground" data-testid="entity-execution-line-badge">
          <Trans>line {cursorLine}</Trans>
        </span>
      )}
      <div className="flex-1" />
      {onNewSession && (
        <button
          type="button"
          onClick={onNewSession}
          title={newSessionLabel}
          className={iconBtn}
          data-testid="entity-execution-new"
        >
          <MessageSquarePlus className="h-3.5 w-3.5" />
        </button>
      )}
      {!historyOnLeft && historyDropdown}
      {settingsSlot}
    </div>
  );
}

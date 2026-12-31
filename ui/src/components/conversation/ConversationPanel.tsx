import { t } from '@lingui/core/macro';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import {
  Conversation,
  FlowMessage,
  GraphContext,
  Task,
  Trigger,
  TypeId,
  isRemoteControlKind,
  isStaffTicket,
  remoteControlTitle,
} from '@sdk';
import { conversationSenderId } from './conversation-category';
import { useAuth, useCloudStatus, useEntity } from '@sdk/react/hooks';
import { ChevronRight, History, PanelRight, PanelRightClose, PanelRightOpen } from 'lucide-react';
import { cn } from '@src/lib/utils';
import { OpenProjectComponent } from '@src/components/open-project-component/open-project-component';
import { useAppIcon } from '@src/components/conversation-app/ConversationIcon';
import { TabbedSideDrawer } from '@src/components/ui/side-drawer';
import { CollapsedSideRail, SideRailButton } from '@src/components/ui/collapsed-side-rail';
import { useProcessesForTarget } from '@src/components/entity-execution-panel/hooks/useProcessesForTarget';
import { ProcessRunsPanel } from '@src/components/process-runs/ProcessRunsPanel';
import type { ProcessEntry } from '@src/components/process-runs/process-run-store';
import { ConversationView } from './ConversationView';
import { useConversationProject } from './useConversationProject';
import {
  ConversationBottomRibbon,
  type ConversationSideTab,
  type ConversationSideTabInfo,
} from './ConversationBottomRibbon';
import {
  AutomationPrefix,
  PhoneAutomationKind,
  PhoneAutomationOutcome,
  useConversationAutomation,
} from '@src/components/automations/AutomationPrefix';
import { MessageAutomationPanel } from '@src/components/automations/MessageAutomationPanel';
import { AssetExchangePinned } from '@src/components/asset-exchange/AssetExchangeLine';
import type { AppDrawer, AppPanel } from '@src/components/conversation-app/useConversationApp';
import { useIsMobile } from '@src/hooks/use-mobile';
import { hasContext } from './conversation-context-aggregation';
import { useConversationMessages } from './conversation-messages-query';
import { ConversationContextPanel } from './ConversationContextPanel';
import { MembersAvatarStack } from './MembersAvatarStack';
import { ChannelParticipants } from './ChannelParticipants';
import { ParticipantsLine } from './ParticipantsLine';
import { TicketHeaderChips } from './TicketHeaderChips';
import { HelpTurnChip } from '@src/components/help/help-request';
import { ConversationMarkChips } from './ChannelMessageExtras';
import { ProjectIconChip } from '@src/components/project/ProjectIconChip';
import { TicketPage } from './TicketPage';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { ConversationTasksButton } from './ConversationTasksButton';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { useConversationTasks } from './task-it';

/** A person closed this app's panel: it no longer opens by itself, on this computer. */
const closedKey = (app: string) => `conversation-app-closed:${app}`;
const isAppKeptClosed = (app: string) => localStorage.getItem(closedKey(app)) !== null;
const keepAppClosed = (app: string, closed: boolean) =>
  closed ? localStorage.setItem(closedKey(app), '1') : localStorage.removeItem(closedKey(app));

interface ConversationPanelProps {
  /** Optional. Project-scoped conversations have no task. */
  task?: Task | null;
  conversationId: string;
  /** Optional sender label for messages whose `sender_name` field is missing. */
  senderName?: string;
  /**
   * Override the "Conversation" header label. Pass `null` to suppress the
   * label entirely. Default: "Conversation".
   */
  headerLabel?: string | null;
  /**
   * Visual density. `compact` matches the inline TaskDetailPanel layout;
   * `default` matches the SharedTaskView layout.
   */
  variant?: 'default' | 'compact';
  className?: string;
  /**
   * URL-derived selected message id (the `/message/<id>` pointer segment).
   * When it changes, the panel syncs its selection to that single bubble —
   * highlight + scroll-into-view follow. Hosts without a message-deep-link
   * URL shape simply omit it and selection stays panel-local.
   */
  selectedMessageId?: string | null;
  /**
   * URL-first bubble clicks: when provided, clicking a message navigates
   * (the host builds the `/message/<id>` dock pointer) instead of writing
   * local selection state — the URL change flows back via
   * `selectedMessageId`. Omitted → local-state selection (embedded hosts).
   */
  onMessageNavigate?: (messageId: string) => void;
  /** URL-carried thread filter (`?thread=<id>`); null = show every thread. */
  threadId?: string | null;
  /** Open a thread (id) or return to the packed list (null). Omitted (an embedded host such as a
   *  task's conversation) → a thread opens in the conversation's own dock, by URL. */
  onThreadNavigate?: (threadId: string | null) => void;
  /** Agent mailbox scope preserved from the URL. */
  agentId?: string | null;
  /** Told which message the composer answers (null: the newest), for a host that draws the participants
   *  line itself. Must be stable. */
  onAnsweringChange?: (messageId: string | null) => void;
}

/**
 * Single source of truth for how a conversation looks anywhere in the app.
 *
 * Layout:
 *   ┌─────────────────────────────────────┬──────────────┐
 *   │  Header (label only — toolbar empty)│              │
 *   │                                     │  Side drawer │
 *   │  ConversationView (bubbles + comp.) │ App|Cntxt|Run│
 *   ├─────────────────────────────────────┴──────────────┤
 *   │  Bottom ribbon (the same tabs, as buttons)         │
 *   └────────────────────────────────────────────────────┘
 *
 * The drawer folds to the right when closed: instead of disappearing, it
 * collapses to a thin vertical strip with a `PanelRightOpen` icon — click
 * the icon to expand it back. The bottom ribbon is the secondary affordance
 * — clicking the active tab there also folds the drawer; clicking either
 * tab when folded re-opens the drawer to that tab.
 *
 * Tabs (left → right) match the ribbon order: the app, Context, Runs. One with nothing in it is not drawn.
 *   - **The app** (`conversation-app/`) is what a special conversation shows beside its chat.
 *   - **Context** is per-message — switching the selected message
 *     wholesale-replaces the panel.
 *   - **Runs** is per-conversation — one row per AgenticProcess (Claude
 *     session) used to service this conversation, regardless of which
 *     message the user is currently looking at.
 *
 * The conversation toolbar deliberately renders no chips. Project / spec /
 * shared-terminal affordances all live in the Context tab now, scoped to
 * whichever message the user has selected.
 */
/**
 * Click-to-rename for the conversation title. Click the text → inline input;
 * Enter/blur commits, Escape cancels. Commit is just ``conv.title = next;
 * conv.save()`` — the backend's save→data_op broadcast updates every other
 * client viewing this conversation (e.g. a second tab) via ``useEntity``.
 */
export function EditableConversationTitle({
  conv,
  fallback,
  className = 'text-xs font-medium',
}: {
  conv: Conversation | null;
  fallback: string;
  /** Text styling (size/weight/truncation) applied to both the static span and the edit input. */
  className?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const automation = useConversationAutomation(conv);
  const mobile = useIsMobile();

  if (!conv)
    return (
      <span className={className} title={fallback}>
        {fallback}
      </span>
    );

  // A machine's Remote control conversation names the machine without the node name's "@".
  const title = isRemoteControlKind(conv.kind) ? remoteControlTitle(conv.title) : (conv.title ?? '');
  const display = title.trim() || fallback;

  const commit = async () => {
    setEditing(false);
    const next = draft.trim();
    if (!next || next === (conv.title ?? '')) return;
    conv.title = next;
    try {
      await conv.save();
      conv.markEdit();
    } catch {
      // best-effort; the optimistic title stays until the next sync
    }
  };

  if (editing) {
    return (
      <input
        autoFocus
        data-testid="conversation-title-input"
        className={cn('min-w-0 flex-1 border-b border-border bg-transparent text-foreground outline-none', className)}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur();
          else if (e.key === 'Escape') setEditing(false);
        }}
      />
    );
  }

  return (
    <span
      data-testid="conversation-title"
      className={cn('cursor-text rounded px-0.5 hover:bg-muted', className)}
      // A channel conversation's name is Flowpad's label for it; the channel has no title to rename.
      title={conv.isChannel ? t`${display} — renames in Flowpad only` : display}
      onClick={() => {
        setDraft(conv.title ?? '');
        setEditing(true);
      }}
    >
      {automation &&
        (mobile ? (
          <>
            <span className="block truncate">
              <PhoneAutomationKind mark={automation} />
            </span>
            <PhoneAutomationOutcome mark={automation} />
          </>
        ) : (
          <AutomationPrefix mark={automation} />
        ))}
      {display}
    </span>
  );
}

export function ConversationPanel({
  task,
  conversationId,
  senderName,
  headerLabel = 'Conversation',
  variant = 'default',
  className,
  selectedMessageId,
  onMessageNavigate,
  threadId,
  onThreadNavigate: hostThreadNavigate,
  agentId,
  onAnsweringChange,
}: ConversationPanelProps) {
  const { navigation: dockNavigation, currentDock } = useDockNavigation();
  const onThreadNavigate = useCallback(
    (id: string | null) =>
      hostThreadNavigate
        ? hostThreadNavigate(id)
        : dockNavigation.openDock(
            DockPointer.forConversation(conversationId, { thread: id, agentId: agentId ?? null }),
          ),
    [hostThreadNavigate, dockNavigation, conversationId, agentId],
  );
  // The conversation's project: which one a launch runs in (saved, or asked through
  // the `OpenProjectComponent` below) and remembering a pick. Remote provenance
  // always lives on the conversation.
  const { data: convEntity } = useEntity<Conversation>(new TypeId(Conversation.type, conversationId));
  // Mapping a conversation to a local project is the desktop's; the hub page has no local folder.
  const { project, dialogProps: mappingDialogProps } = useConversationProject(task ?? undefined, convEntity ?? undefined, {
    enabled: !isHubOnly(),
  });

  // The message whose button asked for its automation. Of this conversation only: the panel outlives a switch to another.
  const [askedMessageId, setAskedMessageId] = useState<string | null>(null);
  const { data: asked } = useEntity<FlowMessage>(askedMessageId ? new TypeId(FlowMessage.type, askedMessageId) : null, {
    watch: true,
  });
  const automation = asked?.conversation_id === conversationId ? asked.writtenByAutomation : null;
  // Drawer + ribbon state. Drawer is collapsible — toggled via the ribbon.
  // Starts minimized: executing a prompt surfaces the run inline via the
  // per-message run-status one-liner (near the Execute button), so the drawer
  // opens only on demand (ribbon toggle or clicking a run-status one-liner).
  const [answeringId, setAnsweringId] = useState<string | null>(null);
  const [sideOpen, setSideOpen] = useState<boolean>(false);
  const [activeSideTab, setActiveSideTab] = useState<ConversationSideTab>('context');
  // The run a message's one-liner asked to open — highlighted in the Runs tab.
  const [focusedRunId, setFocusedRunId] = useState<string | null>(null);
  // Selection drives the bubble highlight + per-row highlight in the
  // aggregated Context panel. It's a list rather than a single id so that
  // clicking a context entity can light up *every* message the entity was
  // contributed by — and so clicking any one of those messages keeps lighting
  // the same entity row.
  //   - Clicking a bubble  → [thatId] (size 1), no entity selected.
  //   - Clicking an entity → that entity's full origin list + the entity's
  //     own row-key so we can light *only* that entity (not every other
  //     entity that happens to share those bubbles).
  // The asymmetry matters: a bubble lighting up doesn't imply every entity
  // attached to it should also light. Entity-mode is the more precise
  // selection — it pins exactly one row to the highlight, plus the bubbles
  // that contributed it.
  const [selectedMessageIds, setSelectedMessageIds] = useState<string[]>([]);
  const [selectedEntityKey, setSelectedEntityKey] = useState<string | null>(null);
  // URL → selection sync (mirrors the transcript viewer's entry-id sync):
  // when the host passes a `/message/<id>` deep-link segment, the panel's
  // selection derives from it. Entity-mode multi-selection stays panel-local
  // (clicking a context entity doesn't change the URL), but any URL change
  // wholesale-replaces it with the single linked bubble.
  useEffect(() => {
    if (!selectedMessageId) return;
    setSelectedMessageIds([selectedMessageId]);
    setSelectedEntityKey(null);
  }, [selectedMessageId]);
  const selectOneMessage = useCallback(
    (id: string) => {
      // URL-first when the host supports it: navigating re-enters via the
      // `selectedMessageId` effect above. No optimistic local write.
      if (onMessageNavigate) {
        onMessageNavigate(id);
        return;
      }
      setSelectedMessageIds([id]);
      setSelectedEntityKey(null);
    },
    [onMessageNavigate],
  );
  const selectEntity = useCallback((entityKey: string, messageIds: string[]) => {
    setSelectedMessageIds(messageIds);
    setSelectedEntityKey(entityKey);
  }, []);

  // Runs tab target — always the conversation typeid. Approve & Execute
  // stamps every spawned AP with ``target_vfs_path = <conversation typeid>``,
  // so sibling conversations under the same task get independent Runs lists.
  // (Legacy task-scoped APs from before this refactor — Scenarios A/B/C —
  // still exist in the DB stamped with task typeid; they no longer surface
  // here and need to be cleaned up out of band if visibility is desired.)
  const targetStr = convEntity?.typeId ? convEntity.typeId.toString() : '';
  const { processes: runProcesses } = useProcessesForTarget(targetStr, {
    enabled: !!targetStr,
  });
  const runEntries = useMemo<ProcessEntry[]>(() => {
    const toMs = (d: unknown): number => {
      if (d instanceof Date) return d.getTime();
      if (typeof d === 'string') return new Date(d).getTime() || 0;
      return 0;
    };
    return [...runProcesses].sort((a, b) => toMs(b.created_date) - toMs(a.created_date)).map((p) => ({ process: p }));
  }, [runProcesses]);

  const headerWrapper =
    variant === 'compact'
      ? 'flex items-center gap-1.5 text-xs font-medium text-muted-foreground'
      : 'flex h-9 flex-shrink-0 items-center gap-2 border-y border-border px-4 text-xs font-medium text-muted-foreground';

  // Every task of this conversation, for the header's Tasks button.
  const conversationTasks = useConversationTasks(conversationId);

  // The conversation's app, drawn by the view inside the drawer's own tab. It opens by itself where there is room for
  // it beside the chat, until the person closes it there once; beside its own full page it is folded.
  const mobile = useIsMobile();
  const [appPanel, setAppPanel] = useState<AppPanel | null>(null);
  const [appPlace, setAppPlace] = useState<HTMLElement | null>(null);
  const appDrawer = useMemo<AppDrawer>(() => ({ element: appPlace, onPanel: setAppPanel }), [appPlace]);
  const appName = appPanel?.app ?? null;
  const onAppPage = !!currentDock?.showsAppPage(convEntity?.channel_spec?.opens_on_app);
  const AppIcon = useAppIcon(convEntity);
  useEffect(() => {
    if (!appName || mobile || isAppKeptClosed(appName)) return;
    setActiveSideTab('app');
    setSideOpen(!onAppPage);
  }, [appName, mobile, conversationId, onAppPage]);
  // The app has nothing to show any more: its tab is gone, and so is a drawer that was open on it.
  // (The same for the automation of the conversation shown before.)
  const tabGone = (activeSideTab === 'app' && !appPanel) || (activeSideTab === 'automation' && !automation);
  const activeTab: ConversationSideTab = tabGone ? 'context' : activeSideTab;
  const drawerOpen = sideOpen && !tabGone;

  // The automation once asked for, the app, then Context, then Runs. A tab is there when it has something to say;
  // with none, neither are the
  // strip and the ribbon that open them.
  const contextShown = hasContext(useConversationMessages(conversationId), convEntity);
  const tabs: ConversationSideTabInfo[] = [
    ...(automation ? [{ id: 'automation' as const, label: t`Automation`, icon: iconForType(Trigger.type) }] : []),
    ...(appPanel ? [{ id: 'app' as const, label: appPanel.title, icon: PanelRight, badge: appPanel.badge }] : []),
    ...(contextShown ? [{ id: 'context' as const, label: t`Context`, icon: iconForType(GraphContext.type) }] : []),
    ...(runEntries.length ? [{ id: 'runs' as const, label: t`Runs`, icon: History, badge: runEntries.length }] : []),
  ];

  const drawerChildren: Record<ConversationSideTab, React.ReactNode> = {
    automation: automation && (
      <div className="min-h-0 flex-1 overflow-y-auto p-3" data-testid="conversation-automation">
        <MessageAutomationPanel mark={automation} at={asked?.occurredAt ?? ''} />
      </div>
    ),
    app: <div ref={setAppPlace} className="flex min-h-0 flex-1 flex-col" />,
    context: (
      <ConversationContextPanel
        task={task ?? null}
        conversation={convEntity ?? null}
        conversationId={conversationId}
        project={project}
        selectedMessageIds={selectedMessageIds}
        selectedEntityKey={selectedEntityKey}
        onSelectEntity={selectEntity}
      />
    ),
    runs: (
      <ProcessRunsPanel
        entries={runEntries}
        currentEntry={runEntries.find((e) => e.process.id === focusedRunId) ?? null}
      />
    ),
  };

  /** The person opened or closed the drawer. Closing it on the app's tab is remembered for that app. */
  const showSide = (open: boolean, tab: ConversationSideTab = activeTab) => {
    if (appPanel && tab === 'app') keepAppClosed(appPanel.app, !open);
    setActiveSideTab(tab);
    setSideOpen(open);
  };
  // Active tab clicked while drawer is open → collapse the drawer.
  const toggleSideTab = (tab: ConversationSideTab) => showSide(!(sideOpen && activeTab === tab), tab);

  // Clicking a message's run-status one-liner opens that run in the Runs tab,
  // focused on it. Execution itself no longer pops the drawer — the user opens
  // it here on demand. No-op when the conversation has no Runs target.
  const openRun = useCallback(
    (processId: string) => {
      if (!targetStr) return;
      setFocusedRunId(processId);
      setActiveSideTab('runs');
      setSideOpen(true);
    },
    [targetStr],
  );

  const openAutomation = useCallback((messageId: string) => {
    setAskedMessageId(messageId);
    setActiveSideTab('automation');
    setSideOpen(true);
  }, []);

  const { cloudUser } = useAuth();
  const viewerId = conversationSenderId(cloudUser?.id, useCloudStatus().login.user);
  const viewProps = {
    conversationId,
    task,
    senderName,
    project,
    selectedMessageIds,
    onSelectMessage: selectOneMessage,
    onOpenRun: openRun,
    onOpenAutomation: openAutomation,
    threadId,
    onThreadNavigate,
    agentId,
    onAnsweringChange: onAnsweringChange ?? setAnsweringId,
    appDrawer,
  };
  const staffTicket = variant !== 'compact' && isStaffTicket(convEntity, viewerId);

  return (
    <div className={`relative flex h-full min-h-0 flex-1 flex-col ${className ?? ''}`}>
      <div className="flex min-h-0 flex-1">
        <div className="flex min-w-0 flex-1 flex-col">
          {headerLabel !== null && (
            <div className={headerWrapper}>
              <EditableConversationTitle conv={convEntity ?? null} fallback={headerLabel} />
              <TicketHeaderChips conv={convEntity ?? null} />
              <HelpTurnChip conversationId={conversationId} />
              <ConversationTasksButton
                tasks={conversationTasks}
                title={convEntity?.title}
                onShowMessage={selectOneMessage}
              />
              <ConversationMarkChips marks={convEntity?.marks} />
              {convEntity?.project_id && <ProjectIconChip projectId={convEntity.project_id} className="me-auto" />}
              {convEntity?.isChannel ? (
                <ChannelParticipants conversation={convEntity} />
              ) : (
                <MembersAvatarStack typeId={new TypeId(Conversation.type, conversationId)} showInviteButton />
              )}
            </div>
          )}
          {headerLabel !== null && convEntity && (
            <ParticipantsLine
              conversation={convEntity}
              typeId={new TypeId(Conversation.type, conversationId)}
              answeringId={answeringId}
            />
          )}
          <AssetExchangePinned conversationId={conversationId} />
          {/* On a phone the strip and the ribbon are not drawn: the app's panel opens from here. */}
          {appPanel && (
            <button
              type="button"
              className="flex min-h-11 shrink-0 items-center gap-2 rounded-none border-b px-4 text-start text-sm font-medium hover:bg-accent md:hidden"
              onClick={() => showSide(true, 'app')}
              data-testid="conversation-app-open"
            >
              <PanelRight className="h-4 w-4 text-muted-foreground" />
              {appPanel.title}
              {appPanel.badge ? ` ${appPanel.badge}` : ''}
              <ChevronRight className="ms-auto h-4 w-4 text-muted-foreground rtl:rotate-180" />
            </button>
          )}
          {staffTicket ? (
            // A help-desk ticket, for its desk's staff: the ticket and the team's conversation, side by side.
            <TicketPage key={conversationId} {...viewProps} />
          ) : (
            // Keyed so switching conversations RESETS the view's local state. Without it the instance is
            // reused and an in-flight "composing…" line follows you into the next conversation.
            <ConversationView key={conversationId} {...viewProps} />
          )}
        </div>

        <TabbedSideDrawer<ConversationSideTab>
          open={drawerOpen}
          onOpenChange={(open) => showSide(open)}
          closeIcon={PanelRightClose}
          closeLabel={t`Fold drawer`}
          activeTab={activeTab}
          onActiveTabChange={(tab) => showSide(true, tab)}
          tabs={AppIcon ? tabs.map((tab) => (tab.id === 'app' ? { ...tab, icon: AppIcon } : tab)) : tabs}
          keepMounted={['app']}
          width={activeTab === 'app' || activeTab === 'automation' ? 'w-96' : 'w-72'}
          // A phone is one pane: the open drawer takes it, over the chat.
          className="max-md:absolute max-md:inset-0 max-md:z-30 max-md:w-full"
          data-testid="conversation-side-drawer"
        >
          {drawerChildren}
        </TabbedSideDrawer>
        {!drawerOpen && tabs.length > 0 && (
          // Collapsed strip — clicking the drawer icon folds it back open. Desktop chrome, like the ribbon.
          <div className="contents max-md:hidden">
            <CollapsedSideRail data-testid="conversation-side-drawer-collapsed">
              <SideRailButton
                icon={PanelRightOpen}
                label={t`Expand drawer`}
                onClick={() => showSide(true, tabs.some((tab) => tab.id === activeTab) ? activeTab : tabs[0].id)}
              />
            </CollapsedSideRail>
          </div>
        )}
      </div>

      {tabs.length > 0 && (
        <div className="contents max-md:hidden">
          <ConversationBottomRibbon
            tabs={tabs}
            activeSideTab={drawerOpen ? activeTab : null}
            onToggleSideTab={toggleSideTab}
          />
        </div>
      )}

      <OpenProjectComponent {...mappingDialogProps} />
    </div>
  );
}

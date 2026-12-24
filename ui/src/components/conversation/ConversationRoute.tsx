import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowLeft, EllipsisVertical, FolderOpen, Loader2 } from 'lucide-react';
import { Agent, ChannelTransport, Conversation, Project, type Task, TypeId, isHelpdeskKind, isStaffTicket } from '@sdk';
import { conversationSenderId } from './conversation-category';
import { useAuth, useCloudStatus, useProject } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { getHistoryPosition } from '@src/navigation/history-position-store';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { LoginRequiredOverlay } from '@src/components/login-required-overlay';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { ProjectSelectorModal, projectListToSelectorItems } from '@src/components/project-selector';
import {
  canonicalPath,
  selectProjectContext,
  useEnsureProject,
} from '@src/components/project-selector/use-ensure-project';
import { useAllProjects } from '@src/hooks/use-all-projects';
import { notify } from '@src/notifications';
import { Button } from '@src/components/ui/button';
import { Avatar, AvatarFallback } from '@src/components/ui/avatar';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { PhoneMenuButton, TOUCH } from '@src/components/phone-shell/PhoneTopBar';
import { useIsMobile, useMobileLayout } from '@src/hooks/use-mobile';
import { Dialog, DialogClose, DialogContent, DialogTitle, DialogTrigger } from '@src/components/ui/dialog';
import { ConversationAttachmentsButton } from '@src/components/stream-inbox-view/ConversationAttachmentsButton';
import { ConversationTasksButton } from './ConversationTasksButton';
import { initialsFromLabel } from './participant-display';
import { ConversationPanel, EditableConversationTitle } from './ConversationPanel';
import { ItOperationChip } from './ItOperationChip';
import { ConversationHeaderSession } from './ConversationHeaderSession';
import { MembersAvatarStack } from './MembersAvatarStack';
import { TicketHeaderChips } from './TicketHeaderChips';
import { HelpTurnChip } from '@src/components/help/help-request';
import { ParticipantsLine } from './ParticipantsLine';
import { ConversationAutomationChip } from './ConversationAutomationChip';
import { ChannelParticipants } from './ChannelParticipants';
import { ConversationMarkChips } from './ChannelMessageExtras';
import { rememberProject } from './apply-project-choice';
import { useConversation } from './useConversation';
import { useConversationTasks } from './task-it';
import { isHubOnly } from '@src/navigation/hub-runtime';

function conversationHasPrivateProject(conversation: Conversation | null | undefined): boolean {
  if (!conversation) return false;
  if (conversation.project_id) return true;
  return (conversation.privateContextEntities ?? []).some((typeId) => typeId.type === Project.type);
}

function ConversationSetProjectButton({ conversation, task }: { conversation: Conversation; task?: Task | null }) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const { projects, isLoading } = useAllProjects({ enabled: open });
  const projectItems = useMemo(() => projectListToSelectorItems(projects), [projects]);
  const ensureProject = useEnsureProject();
  const { project: currentProject } = useProject();

  const selectedId = useMemo(() => {
    const currentPath = currentProject?.fs_storage_mount_path || currentProject?.name || '';
    return currentPath ? canonicalPath(currentPath) : null;
  }, [currentProject?.fs_storage_mount_path, currentProject?.name]);

  const handleSelect = useCallback(
    async (id: string) => {
      const picked = projectItems.find((item) => item.id === id);
      if (!picked?.path || !conversation.id || saving) return;
      setSaving(true);
      try {
        const project = await ensureProject(picked.path, { select: false });
        if (!(await rememberProject({ task, conversation }, project))) {
          throw new Error('Project selection did not persist');
        }
        await selectProjectContext(project);
        notify.success({ title: t`Conversation project set`, message: project.displayName });
      } catch (err) {
        console.error('[conversation] set project failed', err);
        notify.error({ title: t`Failed to set project` });
      } finally {
        setSaving(false);
      }
    },
    [conversation, ensureProject, projectItems, saving, t, task],
  );

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        disabled={saving}
        title={t`Set conversation project`}
        className="inline-flex h-7 items-center gap-1.5 rounded border border-dashed border-border px-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-60"
      >
        {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderOpen className="h-3.5 w-3.5" />}
        <span>
          <Trans>Set project</Trans>
        </span>
      </button>
      <ProjectSelectorModal
        open={open}
        onOpenChange={setOpen}
        projects={projectItems}
        selectedId={selectedId}
        onSelect={(id) => void handleSelect(id)}
        isLoading={isLoading}
        title={t`Set project`}
      />
    </>
  );
}

/**
 * Top-level renderer for the `/dock/conversation/<id>` route.
 *
 * Loads the Conversation + parent Task and embeds the same `ConversationPanel`
 * that task views use, with a thin header (back arrow + subject). Drop-in
 * landing target for stream inbox clicks and the email "view task" deep-link.
 *
 * Self-contained pointer resolution — matches the convention used by every
 * other dock tab (TasksViewer, LensViewer, …): read
 * `currentDock` directly, parse the pointer's first segment as the entity id,
 * and treat anything else as "no entity". Safe against the all-tabs-mounted
 * issue where a hidden tab would otherwise see another route's pointer.
 */
export function ConversationRoute() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { cloudUser } = useAuth();
  const viewerId = conversationSenderId(cloudUser?.id, useCloudStatus().login.user);
  // Signed in as a person OR an agent Identity: `cloudUser` alone is empty on an agent's box.
  const signedIn = useCloudAuthed();
  const hub = isHubOnly();
  const isMobile = useIsMobile();
  const mobile = useMobileLayout();

  // Hidden tabs are kept mounted by Radix Tabs (data-[state=inactive]:hidden),
  // so when the URL points at a different view this component still re-renders
  // — and currentDock.pointer is whatever the *active* tab's pointer is (e.g.
  // an agentic_process or shell id). Bail unless the dock is actually pointing
  // at a conversation; otherwise we'd feed a foreign id into useConversation
  // and TypeId would throw "Invalid type-id: conversation, agentic_process-…".
  const { conversationId, messageId } = useMemo(() => {
    if (currentDock?.viewType !== ViewType.CONVERSATION) {
      return { conversationId: null, messageId: null };
    }
    // Pointer grammar: <conversationId>[/message/<messageId>]. The message
    // segment deep-links a specific bubble — selection + scroll derive from it.
    return DockPointer.parseConversationPointer(currentDock?.pointer);
  }, [currentDock?.viewType, currentDock?.pointer]);

  // Which thread the feed is filtered to. OPTIONS, not the pointer — so the
  // filter is linkable and reload-safe without minting a second tab.
  const threadId = currentDock?.viewType === ViewType.CONVERSATION ? (currentDock.threadId ?? null) : null;
  const agentId = currentDock?.viewType === ViewType.CONVERSATION ? currentDock.agentScopeId : null;

  const scopeKey = agentId && conversationId ? `${agentId}:${conversationId}` : null;
  // The message the composer answers, said by the view below: on email it decides the To / Cc line above it.
  const [answeringId, setAnsweringId] = useState<string | null>(null);
  const [scopeDecision, setScopeDecision] = useState<{ key: string; allowed: boolean | null } | null>(null);
  const scopeAllowed = !scopeKey ? true : scopeDecision?.key === scopeKey ? scopeDecision.allowed : null;
  useEffect(() => {
    let live = true;
    if (!agentId || !conversationId || !scopeKey) return;
    setScopeDecision({ key: scopeKey, allowed: null });
    // The agent as it is (cache or fetch) — never `new Agent({ id })`, which would replace the loaded one.
    void Agent.getById(agentId)
      .then((scopedAgent) => {
        if (!scopedAgent) throw new Error('agent not found');
        return scopedAgent.streamInboxScope();
      })
      .then((scope) => {
        if (live) setScopeDecision({ key: scopeKey, allowed: scope.conversation_ids.includes(conversationId) });
      })
      .catch(() => {
        if (live) setScopeDecision({ key: scopeKey, allowed: false });
      });
    return () => {
      live = false;
    };
  }, [agentId, conversationId, scopeKey]);

  const { conversation, task, senderName, taskMissing } = useConversation(scopeAllowed ? conversationId : null);
  const conversationTasks = useConversationTasks(conversationId);

  // Stable TypeId for the members stack — useMembers' fetch effect depends on
  // the typeid by reference, so an inline `new TypeId(...)` would re-arm it on
  // every render.
  const convTypeId = useMemo(
    () => (conversationId ? new TypeId(Conversation.type, conversationId) : null),
    [conversationId],
  );

  // URL-first message selection: a bubble click only navigates — the URL
  // change flows back down as `selectedMessageId`, which drives the
  // highlight + scroll-into-view (no optimistic local selection writes).
  const handleMessageNavigate = useCallback(
    (id: string) => {
      if (!conversationId) return;
      navigation.openDock(DockPointer.forConversation(conversationId, { messageId: id, agentId }));
    },
    [navigation, conversationId, agentId],
  );

  // Opening / closing a thread is a NAVIGATION, like every other selection
  // here — the view never filters itself.
  const handleThreadNavigate = useCallback(
    (id: string | null) => {
      if (!conversationId) return;
      navigation.openDock(DockPointer.forConversation(conversationId, { thread: id, agentId }));
    },
    [navigation, conversationId, agentId],
  );

  const goBack = () => {
    if (mobile && getHistoryPosition().canGoBack) return navigation.goBack();
    const streamInbox = agentId ? DockPointer.forAgentStreamInbox(agentId) : DockPointer.forStreamInbox();
    if (mobile) navigation.openDockOnThisPage(streamInbox);
    else navigation.openDock(streamInbox);
  };

  if (!conversationId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>No conversation specified.</Trans>
      </div>
    );
  }

  if (agentId && scopeAllowed === null) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Loading conversation…</Trans>
      </div>
    );
  }

  if (agentId && !scopeAllowed) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-sm text-muted-foreground">
        <Trans>This conversation is not in this Agent stream inbox.</Trans>
        <Button variant="outline" size="sm" onClick={goBack}>
          <ArrowLeft className="me-1.5 h-3.5 w-3.5" />
          <Trans>Back to stream inbox</Trans>
        </Button>
      </div>
    );
  }

  // Thin header (back arrow + subject) shared by the logged-out and loaded
  // states so the back affordance + styling stay in one place. The subject is
  // the conversation's own click-to-rename title (same component as the panel
  // header) — a rename here saves with Hub-Reflect and fans out to every
  // member. Untitled conversations fall back to the generic "Conversation".
  const staffTicket = isStaffTicket(conversation, viewerId);
  const headerTools = (
    <>
      {/* Open-the-session / launch-a-worker — the conversation always shows
          exactly one of the two (never neither). Logged-out skips it. */}
      {!hub && cloudUser && conversation && <ConversationHeaderSession conversation={conversation} task={task} />}
      {conversation?.id && <ConversationAutomationChip conversationId={String(conversation.id)} />}
      {/* Roster fetch is pointless under the logged-out overlay — skip it. */}
      {/* A channel's people are on the channel — no roster to fetch, nobody to invite. */}
      {conversation?.isChannel
        ? !staffTicket && <ChannelParticipants conversation={conversation} />
        : // A ticket's people are the asker and the desk: no roster to show them, nobody to invite.
          cloudUser &&
          convTypeId &&
          !isHelpdeskKind(conversation?.kind) && <MembersAvatarStack typeId={convTypeId} showInviteButton />}
    </>
  );
  const contextChips = (
    <>
      {/* The one who asked sees their ticket as one (the desk, its state); staff see theirs above. */}
      {!staffTicket && <TicketHeaderChips conv={conversation ?? null} />}
      {conversationId && <HelpTurnChip conversationId={conversationId} />}
      <ConversationTasksButton
        tasks={conversationTasks}
        title={conversation?.title}
        onShowMessage={handleMessageNavigate}
      />
      <ItOperationChip conv={conversation ?? null} />
      <ConversationMarkChips marks={conversation?.marks} />
    </>
  );
  const header = (
    <div
      className={
        mobile
          ? 'mobile-header border-b'
          : 'flex shrink-0 items-center gap-2 border-b px-3 py-1.5 md:grid md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]'
      }
    >
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <button
          type="button"
          onClick={goBack}
          className={
            mobile ? TOUCH : 'touch-target rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground'
          }
          title={mobile ? t`Back` : t`Back to stream inbox`}
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <Avatar className="h-8 w-8 md:hidden">
          <AvatarFallback className="text-xs">{initialsFromLabel(conversation?.title, 1)}</AvatarFallback>
        </Avatar>
        {/* A ticket, for its desk's staff: its desk comes first, then what it is about. Its status is managed
            in the ticket page's Team header, not in this bar. */}
        {staffTicket && conversation?.isChannel && <ChannelParticipants conversation={conversation} />}
        <EditableConversationTitle
          conv={conversation ?? null}
          fallback={t`Conversation`}
          className="min-w-0 flex-1 truncate text-sm font-semibold"
        />
        {!mobile && contextChips}
      </div>
      <div className="flex justify-center max-md:hidden">
        {/* A local project and a local worker are the desktop's; the hub page offers neither. */}
        {!hub && conversation && !conversationHasPrivateProject(conversation) && (
          <ConversationSetProjectButton conversation={conversation} task={task} />
        )}
      </div>
      {/* A phone has no room for the tools: they sit behind ⋮. Mounted in one place only — each tool fetches. */}
      {mobile ? (
        <Dialog>
          <DialogTrigger asChild>
            <button
              type="button"
              className={TOUCH}
              aria-label={t`Conversation tools`}
              data-testid="conversation-phone-menu"
            >
              <EllipsisVertical className="size-5" />
            </button>
          </DialogTrigger>
          <DialogContent aria-describedby={undefined} className="gap-3">
            <DialogTitle>
              <Trans>Conversation</Trans>
            </DialogTitle>
            {!hub && conversationTasks.length === 1 && conversationTasks[0].id && (
              <DialogClose
                className="min-h-11 truncate text-start font-medium"
                onClick={() => navigation.openDock(DockPointer.forTasks(conversationTasks[0].id, { conversationId }))}
              >
                <Trans>Open task</Trans> · {conversationTasks[0].title}
              </DialogClose>
            )}
            {!!conversation?.attachment_count && !hub && (
              <ConversationAttachmentsButton
                conversationId={conversationId}
                count={conversation.attachment_count}
                label={t`Shared files`}
              />
            )}
            <div className="flex min-w-0 flex-wrap items-center gap-2 [&_button]:min-h-11">{contextChips}</div>
            {conversation && (
              <ParticipantsLine conversation={conversation} typeId={convTypeId} answeringId={answeringId} />
            )}
            <div className="flex min-w-0 flex-wrap items-center gap-3 [&_button]:min-h-11 [&_button]:min-w-11">
              {headerTools}
            </div>
          </DialogContent>
        </Dialog>
      ) : isMobile ? (
        <Popover>
          <PopoverTrigger asChild>
            <button
              type="button"
              className={TOUCH}
              title={t`More`}
              aria-label={t`More`}
              data-testid="conversation-phone-menu"
            >
              <EllipsisVertical className="h-5 w-5" />
            </button>
          </PopoverTrigger>
          <PopoverContent align="end" className="flex w-auto flex-col items-end gap-2 p-2">
            {headerTools}
          </PopoverContent>
        </Popover>
      ) : (
        <div className="flex min-w-0 items-center justify-end gap-2">{headerTools}</div>
      )}
      {!mobile && <PhoneMenuButton />}
    </div>
  );

  // Signed out → don't get stuck on "Loading conversation…" (the hub fetch
  // 401s and never resolves). Show the standard chrome with a Login CTA
  // overlay instead, regardless of whether the conversation is cached locally.
  // What Flowpad keeps on this computer (an automation's answer, a page asking for access) needs no sign-in.
  const spec = conversation?.channel_spec;
  const staysHere = spec?.transport === ChannelTransport.Flowpad && spec.needs_cloud_login === false;
  if (!signedIn && !staysHere) {
    return (
      <div className="relative flex h-full flex-col">
        <LoginRequiredOverlay
          description={t`Sign in to your Flowpad Cloud account to view and reply to this conversation.`}
        />
        {header}
      </div>
    );
  }

  if (!conversation) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Loading conversation…</Trans>
      </div>
    );
  }

  // Task is optional: project-scoped conversations don't have one. Only block
  // on "loading task" when the conversation references a task that hasn't
  // materialised locally yet.
  if (taskMissing) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Loading task context…</Trans>
      </div>
    );
  }

  return (
    <div className={mobile ? 'mobile-page' : 'flex h-full flex-col'}>
      {header}
      {!isMobile && <ParticipantsLine conversation={conversation} typeId={convTypeId} answeringId={answeringId} />}
      <div className="flex min-h-0 flex-1 flex-col">
        <ConversationPanel
          task={task}
          conversationId={conversationId}
          senderName={senderName}
          // Title + members stack live in the route header above — suppress
          // the panel's own header row so the subject isn't rendered twice.
          headerLabel={null}
          selectedMessageId={messageId}
          onMessageNavigate={handleMessageNavigate}
          threadId={threadId}
          onThreadNavigate={handleThreadNavigate}
          agentId={agentId}
          onAnsweringChange={setAnsweringId}
        />
      </div>
    </div>
  );
}

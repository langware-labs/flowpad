import { lazy, type ReactNode, Suspense, useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowDownLeft, ArrowUpRight, LifeBuoy, ListTodo, type LucideIcon, Maximize2, Plus } from 'lucide-react';
import { Conversation, type HelpOrigin, PageId, settleTicket, taskAssignee, taskReporter, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { ConversationHeaderSession } from '@src/components/conversation/ConversationHeaderSession';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { chromeEntityActionClassName } from '@src/components/entity-actions/action-button-styles';
import { NavBadge } from '@src/components/ui/nav-badge';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import {
  type HelpDirection,
  isWaitingForReply,
  splitHelpRows,
  useMyVibeTasks,
  type VibeTaskRow,
} from '@src/hooks/use-my-vibe-tasks';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { HelpAsk } from './help-request';
import { HelpRequestList, useHelpRequests } from './MyHelpRequests';
import { useUiActionRequest } from '@src/navigation/ui-actions';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { ViewType } from '@src/types/ViewType';

const AskForHelpDialog = lazy(() =>
  import('./AskForHelpDialog').then((m) => ({ default: m.AskForHelpDialog })),
);

/**
 * "Count me in" — the app's SINGLE get-help affordance, in the top bar, marked by
 * the raised-hand figure (the collaborate glyph this replaces; there is no
 * second button beside it). One click, one simple dialog: it creates a TASK,
 * assigns it (so the work lands on the other person's board), and sends them a
 * message carrying the issue plus the task chips and the session transcript.
 *
 * It is also the CURRENT TASK button: while help tasks I opened or was asked, in
 * any project, are still open, a click lists them — each opens the conversation it was
 * asked in — with "New request" beside them, and the icon counts the messages
 * waiting across them. Open desk tickets are listed with them: they have no task, so they come
 * from `helpRequests()`, read again when the list or the dialog opens or closes.
 */
export function AskForHelpButton({
  projectId,
  sessionTypeId,
  origin,
}: {
  projectId: string | null;
  /** The session on screen — what the diagnostic says the person was in. */
  sessionTypeId: TypeId | null;
  /** Where the ask is made from. */
  origin: HelpOrigin;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { rows, incoming, local, staffTickets, unread } = useMyVibeTasks();
  const people = useTaskPeople();
  const [listOpen, setListOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  // Bumped after a ticket is closed from the list, so the list is read again.
  const [closedCount, setClosedCount] = useState(0);
  const requests = useHelpRequests(`${listOpen}:${dialogOpen}:${closedCount}`);
  const tickets = requests.filter((row) => row.kind === 'desk' && row.status === 'open');
  // My own tasks and the desk tickets I staff always wait on me.
  const mineCount = local.length + staffTickets.length;
  const total = rows.length + incoming.length + tickets.length + mineCount;
  const hasList = total > 0;
  // A request either waits on me ("Needs you", what the badge counts) or on the other side ("Open tasks"):
  // the two tabs never share a row.
  const waitingOnMe = splitHelpRows(rows, incoming, tickets);
  const waitingOnOthers = splitHelpRows(rows, incoming, tickets, false);
  const needsMeCount =
    waitingOnMe.incoming.length + waitingOnMe.outgoing.length + waitingOnMe.tickets.length + mineCount;
  const othersCount = total - needsMeCount;
  const [tab, setTab] = useState<'needs-me' | 'open'>('needs-me');
  // "ask someone for help" (smart navigation): the same dialog the button opens.
  useUiActionRequest(['ask-for-help-dialog'], () => setDialogOpen(true));

  const button = (
    <button
      type="button"
      onClick={hasList ? undefined : () => setDialogOpen(true)}
      title={hasList ? t`Your help requests` : t`Ask someone for help`}
      className={cn(chromeEntityActionClassName, 'relative', hasList && 'text-primary')}
      data-testid="vibe-assign-task"
      data-open-tasks={rows.length}
      data-incoming-tasks={incoming.length}
      data-needs-me={needsMeCount}
    >
      <FlowIcon icon="flowpad.person-raised-hand" className="h-5 w-5" />
      {/* How many requests wait on me; unread replies tint it red. */}
      <NavBadge
        count={needsMeCount}
        testId="vibe-help-count"
        className={cn(
          '-end-1.5 -top-1.5',
          unread + tickets.reduce((sum, row) => sum + row.unread, 0) === 0 && 'bg-primary text-primary-foreground',
        )}
      />
    </button>
  );

  // URL-first: a row only navigates; the conversation's loader and view do the rest.
  const openRow = (row: VibeTaskRow) => {
    setListOpen(false);
    navigation.openDock(
      row.conversationId
        ? DockPointer.forConversation(row.conversationId)
        : DockPointer.forAssetEditorByTypeId('task', row.task.typeId),
    );
  };

  /** Who a row is from or with, under its title. */
  const subtitle = (row: VibeTaskRow, direction: HelpDirection) => {
    if (direction === 'incoming') return t`From ${people.label(taskReporter(row.task))}`;
    if (direction === 'outgoing') return people.label(taskAssignee(row.task));
    if (row.task.sender_name) return t`From ${row.task.sender_name}`;
    return taskAssignee(row.task) ? t`Assigned to you` : t`No assignee`;
  };

  const taskRow = (row: VibeTaskRow, direction: HelpDirection) => (
    <div
      key={row.task.id}
      role="button"
      tabIndex={0}
      onClick={() => openRow(row)}
      onKeyDown={(e) => e.key === 'Enter' && openRow(row)}
      className="flex w-full cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-start text-sm hover:bg-accent"
      data-testid={`vibe-help-task-${row.task.id}`}
      data-direction={direction}
    >
      <span className="min-w-0 flex-1">
        <span className="block truncate">{row.task.title || t`Untitled request`}</span>
        <span className="block truncate text-xs text-foreground/75">{subtitle(row, direction)}</span>
        {direction === 'outgoing' && row.conversationId && isWaitingForReply(row.task) && (
          <HelpAsk conversationId={row.conversationId} task={row.task} />
        )}
      </span>
      {row.conversationId && <TaskContextWorker conversationId={row.conversationId} task={row.task} />}
      <NavBadge count={row.unread} className="static shrink-0" testId={`vibe-help-task-unread-${row.task.id}`} />
    </div>
  );

  const shown = tab === 'open' ? waitingOnOthers : waitingOnMe;

  return (
    <>
      {hasList ? (
        <Popover open={listOpen} onOpenChange={setListOpen}>
          <PopoverTrigger asChild>{button}</PopoverTrigger>
          <PopoverContent align="end" className="max-h-[70vh] w-80 overflow-y-auto p-1" data-testid="vibe-help-tasks">
            {/* First and pinned: a long list never hides it. */}
            <div className="sticky -top-1 z-10 -mx-1 -mt-1 mb-1">
              <div className="border-b bg-popover p-1">
                <button
                  type="button"
                  onClick={() => {
                    setListOpen(false);
                    setDialogOpen(true);
                  }}
                  className="flex h-8 w-full items-center justify-center gap-2 rounded-md bg-primary px-3 text-sm font-medium text-primary-foreground hover:bg-primary/90"
                  data-testid="vibe-help-new"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <Trans>New request</Trans>
                </button>
              </div>
            </div>
            <div className="mb-1 flex gap-1 border-b pb-1">
              <SegmentedControl
                options={[
                  ['needs-me', `${t`Needs you`} (${needsMeCount})`],
                  ['open', `${t`Open tasks`} (${othersCount})`],
                ]}
                value={tab}
                onChange={setTab}
                testId="vibe-help-tab"
                className="w-full"
              />
              <button
                type="button"
                title={t`Open the full list`}
                onClick={() => {
                  setListOpen(false);
                  navigation.openPage(isHubOnly() ? PageId.HUB : PageId.DESK, ViewType.MY_TASKS, tab === 'open' ? 'open' : undefined);
                }}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-input bg-background text-foreground hover:bg-accent hover:text-accent-foreground"
                data-testid="vibe-help-expand"
              >
                <Maximize2 className="h-3.5 w-3.5" />
              </button>
            </div>
            {tab === 'needs-me' && needsMeCount === 0 && (
              <div className="px-2 py-1.5 text-xs text-muted-foreground" data-testid="vibe-help-nothing-waiting">
                <Trans>Nothing waits on you. Open tasks lists the requests waiting for a reply.</Trans>
              </div>
            )}
            {tab === 'open' && othersCount === 0 && (
              <div className="px-2 py-1.5 text-xs text-muted-foreground" data-testid="vibe-help-nothing-tracked">
                <Trans>Nothing waits on someone else.</Trans>
              </div>
            )}
            {shown.incoming.length > 0 && (
              <>
                <SectionHeader icon={ArrowDownLeft}>
                  <Trans>Asked of you</Trans>
                </SectionHeader>
                {shown.incoming.map((row) => taskRow(row, 'incoming'))}
              </>
            )}
            {shown.outgoing.length + shown.tickets.length > 0 && (
              <>
                <SectionHeader icon={ArrowUpRight}>
                  <Trans>You asked</Trans>
                </SectionHeader>
                {shown.outgoing.map((row) => taskRow(row, 'outgoing'))}
                <HelpRequestList
                  rows={shown.tickets}
                  onOpen={(row) => {
                    setListOpen(false);
                    navigation.openDock(DockPointer.forConversation(row.conversation_id));
                  }}
                  onClose={(row) =>
                    void settleTicket(row.conversation_id, 'close')
                      .catch((err) => console.error('[help] close ticket failed', row.conversation_id, err))
                      .then(() => setClosedCount((n) => n + 1))
                  }
                />
              </>
            )}
            {tab === 'needs-me' && local.length > 0 && (
              <>
                <SectionHeader icon={ListTodo}>
                  <Trans>Your tasks</Trans>
                </SectionHeader>
                {local.map((row) => taskRow(row, 'local'))}
              </>
            )}
            {tab === 'needs-me' && staffTickets.length > 0 && (
              <>
                <SectionHeader icon={LifeBuoy}>
                  <Trans>Desk tickets</Trans>
                </SectionHeader>
                {staffTickets.map((ticket) => (
                  <button
                    key={ticket.id}
                    type="button"
                    onClick={() => {
                      setListOpen(false);
                      navigation.openDock(DockPointer.forConversation(ticket.id));
                    }}
                    className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-start text-sm hover:bg-accent"
                    data-testid={`vibe-help-staff-ticket-${ticket.id}`}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{ticket.title || t`Untitled request`}</span>
                      <span className="block truncate text-xs text-foreground/75">
                        {ticket.picked_up_by?.length ? t`Picked up by you` : t`Waiting for pickup`}
                      </span>
                    </span>
                  </button>
                ))}
              </>
            )}
          </PopoverContent>
        </Popover>
      ) : (
        button
      )}

      {dialogOpen && (
        <Suspense fallback={null}>
          <AskForHelpDialog
            open={dialogOpen}
            onOpenChange={setDialogOpen}
            projectId={projectId}
            sessionTypeId={sessionTypeId}
            origin={origin}
            openTasks={rows}
            onOpenExisting={(row) => {
              setDialogOpen(false);
              openRow(row);
            }}
          />
        </Suspense>
      )}
    </>
  );
}

/** A group's heading in the list. */
function SectionHeader({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex items-center gap-1 px-2 py-1.5 text-xs font-medium text-muted-foreground">
      <Icon className="h-3 w-3" />
      {children}
    </div>
  );
}

/**
 * A request row's context worker: the conversation header's own launcher, on the task's conversation —
 * a session that starts with that conversation as its context, or Open once it has one.
 */
function TaskContextWorker({ conversationId, task }: { conversationId: string; task: VibeTaskRow['task'] }) {
  const typeId = useMemo(() => new TypeId(Conversation.type, conversationId), [conversationId]);
  const { data: conversation } = useEntity<Conversation>(typeId);
  return (
    // The row navigates on click; the launcher is its own action.
    <span className="shrink-0" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
      <ConversationHeaderSession conversation={conversation ?? null} task={task} testIdPrefix={`vibe-help-worker-${task.id}`} hideSessionName />
    </span>
  );
}

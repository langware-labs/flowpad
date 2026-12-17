import { useMemo } from 'react';
import {
  Conversation,
  ConversationStatus,
  ExpressionNode,
  isSelfAssigned,
  isTaskAssignee,
  isTaskReporter,
  QueryFilter,
  QueryRequest,
  Task,
  taskAssignee,
  TaskKind,
  type TaskViewer,
} from '@sdk';
import { useAuth, useEntitiesQuery } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { ticketStaff, ticketState } from '@src/components/conversation/conversation-category';
import { useEntityBatch } from '@src/components/entity-batch/EntityBatchHydrator';
import { allOf } from '@src/components/stream-inbox-view/channel-owner';
import {
  ALL_TASK_STATUSES,
  byNewestTask,
  isDelegatedTask,
  isOpenTask,
  statusFamily,
  TaskStatus,
} from '@src/components/task-bar/task-utils';
import { useTaskViewer } from '@src/hooks/use-my-email';

export interface VibeTaskRow {
  task: Task;
  /** The conversation the task was asked in (`Task.conversationId`); null when none was sent
   *  (assigned to yourself). */
  conversationId: string | null;
  /** Messages waiting in that conversation — the backend's `Conversation.unread_count`. */
  unread: number;
  /** How many messages that conversation has; undefined while it is not loaded, null when there is none. */
  messages?: number | null;
}

/**
 * My open help tasks, newest first: still going (not done / failed / canceled, not archived) and
 * opened by me. "Opened by me" is the task's reporter — assigning stamps the asker there — so the
 * helper's received copy (reporter unset, assignee = them) is never listed on their button.
 * `me` is a person (hub user id and email) or a bare email; the user id decides when both sides have one.
 */
export function openHelpTasks(tasks: Task[], me: TaskViewer): Task[] {
  return tasks.filter((task) => isTaskReporter(task, me) && isOpenTask(task)).sort(byNewestTask);
}

/** Open help tasks someone else asked of me: assigned to me, reported by another person. */
export function incomingHelpTasks(tasks: Task[], me: TaskViewer): Task[] {
  return tasks
    .filter((task) => isTaskAssignee(task, me) && !isTaskReporter(task, me) && isOpenTask(task))
    .sort(byNewestTask);
}

/**
 * A plain task two people hold: the hub has it (`remote`, what assigning to a person makes) and I did not
 * give it to myself. One I gave myself is my own task, even when the hub holds it.
 */
export const isSharedPlainTask = (task: Task) => !!task.remote && !isSelfAssigned(task);

/**
 * Of the open plain tasks, the ones not shared ({@link isSharedPlainTask}) that are mine to do: assigned to me ("Task it",
 * the board) or to nobody. One with another assignee, an agent's (delegated) or a group's member row is not.
 */
export function myLocalTasks(tasks: Task[], me: TaskViewer): Task[] {
  return tasks
    .filter((task) => {
      if (isSharedPlainTask(task) || task.parent_id || isDelegatedTask(task)) return false;
      return (!taskAssignee(task) || isTaskAssignee(task, me)) && isOpenTask(task);
    })
    .sort(byNewestTask);
}

/**
 * Of the open desk tickets, the ones that wait on me as staff: one nobody picked up yet, or one I picked up.
 * A ticket I opened myself, one another staffer picked up, a closed or an archived one does not.
 */
export function staffTicketsOnMe(tickets: Conversation[], cloudUserId: string | null): Conversation[] {
  return tickets.filter((ticket) => {
    if (ticket.archived || (!!cloudUserId && ticket.initiated_by === cloudUserId)) return false;
    const inputs = {
      status: ticket.status,
      initiatedBy: ticket.initiated_by,
      members: ticket.members,
      pickedUpBy: ticket.picked_up_by,
      staffed: ticket.staffed,
    };
    const state = ticketState(inputs);
    if (state === 'waiting') return true;
    return state === 'picked' && !!cloudUserId && ticketStaff(inputs).some((member) => member.user_id === cloudUserId);
  });
}

/** Each open task with its conversation's waiting messages, and the total — what the button shows. */
export function vibeTaskRows(
  open: Task[],
  conversations: Pick<Conversation, 'id' | 'unread_count' | 'message_count'>[],
): { rows: VibeTaskRow[]; unread: number } {
  const unreadById = new Map(conversations.map((c) => [c.id, c.unread_count ?? 0]));
  const countById = new Map(conversations.map((c) => [c.id, c.message_count]));
  const rows = open.map((task) => {
    const conversationId = task.conversationId;
    return {
      task,
      conversationId,
      unread: conversationId ? (unreadById.get(conversationId) ?? 0) : 0,
      messages: conversationId ? countById.get(conversationId) : null,
    };
  });
  return { rows, unread: rows.reduce((sum, row) => sum + row.unread, 0) };
}

/** A help task whose last word was the person it is assigned to: it waits for the other side. */
export function isWaitingForReply(task: Pick<Task, 'status'>): boolean {
  return task.status === TaskStatus.WAITING_REPLY;
}

/**
 * Which open requests wait on ME — what the button counts and the "Needs you" tab lists:
 * - asked of me, unless I replied and it waits for them (`waiting_reply`);
 * - asked by me, when the helper asked me to check the fix or asked a question (`waiting_reply`);
 * - a desk ticket of mine with an unread reply.
 * With `onMe` false, the rest: what waits on the other side, the "Open tasks" tab. A request is in exactly one.
 */
export function splitHelpRows<T extends { unread: number }>(
  rows: VibeTaskRow[],
  incoming: VibeTaskRow[],
  tickets: T[],
  onMe = true,
): { incoming: VibeTaskRow[]; outgoing: VibeTaskRow[]; tickets: T[] } {
  return {
    incoming: incoming.filter((row) => needsMe(row, 'incoming') === onMe),
    outgoing: rows.filter((row) => needsMe(row, 'outgoing') === onMe),
    tickets: tickets.filter((row) => row.unread > 0 === onMe),
  };
}

/** How a row reached the button: asked of me, asked by me, or my own task of this machine only. */
export type HelpDirection = 'incoming' | 'outgoing' | 'local';

/** One request waits on me: asked of me and it is the helper's turn; asked by me and the helper handed it
 *  back (Fixed / a question), or I hold it myself (I took it back); my own task of this machine, always.
 *  A message alone is not a turn — it is the unread count, not the badge. */
export function needsMe(row: VibeTaskRow, direction: HelpDirection): boolean {
  if (direction === 'local') return true;
  if (direction === 'incoming') return !isWaitingForReply(row.task);
  return isWaitingForReply(row.task) || isSelfAssigned(row.task);
}

// Every project and none: a request does not follow the project on screen.
export const VIBE_HELP_TASKS = new QueryRequest({ type: Task.type, name: 'vibeHelpTasks', query: { kind: TaskKind.VIBE } });
/** Every plain task still to do. One two people hold ({@link isSharedPlainTask}) waits on one of them like
 *  a help request does; any other waits on me when it is mine ({@link myLocalTasks}). */
export const OPEN_PLAIN_TASKS = new QueryRequest({
  type: Task.type,
  name: 'openPlainTasks',
  query: new QueryFilter({
    match: allOf([
      new ExpressionNode({ op: '$EQ', operands: ['kind', TaskKind.STANDARD] }),
      // Not in the Done bucket, as `isOpenTask` reads it; `archived` is a status older rows carry.
      new ExpressionNode({
        op: '$NIN',
        operands: ['status', [...ALL_TASK_STATUSES.filter((s) => statusFamily(s) === TaskStatus.DONE), 'archived']],
      }),
    ]),
  }),
});
/** The open tickets a help-desk source delivered here: the ones this login staffs. */
export const OPEN_DESK_TICKETS = new QueryRequest({
  type: Conversation.type,
  name: 'openDeskTickets',
  query: new QueryFilter({
    match: allOf([
      new ExpressionNode({ op: '$EQ', operands: ['channel', 'helpdesk'] }),
      new ExpressionNode({ op: '$NE', operands: ['status', ConversationStatus.CLOSED] }),
    ]),
  }),
});

const NO_TASKS: Task[] = [];
const NO_TICKETS: Conversation[] = [];

/** The tasks the button reads, by how each waits: `open` I asked, `asked` asked of me (both shared),
 *  `local` my own. */
export function pendingTaskGroups(help: Task[], plain: Task[], me: TaskViewer) {
  const shared = [...help, ...plain.filter(isSharedPlainTask)];
  return {
    open: openHelpTasks(shared, me),
    asked: incomingHelpTasks(shared, me),
    local: myLocalTasks(plain, me),
  };
}

/**
 * The "Ask for help" button's state: every open help task I opened or was asked, every plain task I share
 * with someone, my own tasks of this machine and the desk tickets waiting on me as staff, in any project
 * or none, each task with its conversation's unread count. Live: a new reply, a read, an assignment, a
 * pickup or a close repaints it.
 */
export function useMyVibeTasks(): {
  rows: VibeTaskRow[];
  incoming: VibeTaskRow[];
  /** My own tasks of this machine only: all of them wait on me. */
  local: VibeTaskRow[];
  /** Desk tickets waiting on me as staff. */
  staffTickets: Conversation[];
  unread: number;
} {
  const started = useAfterPrimaryContent();
  const { data: help = NO_TASKS } = useEntitiesQuery<Task>(VIBE_HELP_TASKS, { enabled: started });
  const { data: plain = NO_TASKS } = useEntitiesQuery<Task>(OPEN_PLAIN_TASKS, { enabled: started });
  const { data: tickets = NO_TICKETS } = useEntitiesQuery<Conversation>(OPEN_DESK_TICKETS, { enabled: started });
  const me = useTaskViewer();
  const cloudUserId = useAuth().cloudUser?.id ?? null;

  const { open, asked, local } = useMemo(() => pendingTaskGroups(help, plain, me), [help, plain, me]);
  const staffTickets = useMemo(() => staffTicketsOnMe(tickets, cloudUserId), [tickets, cloudUserId]);
  const conversationIds = useMemo(
    () => [...open, ...asked, ...local].map((task) => task.conversationId).filter((id): id is string => !!id),
    [open, asked, local],
  );
  const conversations = useEntityBatch<Conversation>(Conversation.type, conversationIds);

  return useMemo(() => {
    const mine = vibeTaskRows(open, conversations);
    const theirs = vibeTaskRows(asked, conversations);
    const own = vibeTaskRows(local, conversations);
    return {
      rows: mine.rows,
      incoming: theirs.rows,
      local: own.rows,
      staffTickets,
      unread: mine.unread + theirs.unread + own.unread,
    };
  }, [open, asked, local, staffTickets, conversations]);
}

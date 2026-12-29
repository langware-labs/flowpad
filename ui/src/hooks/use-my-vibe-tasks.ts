import { useMemo } from 'react';
import {
  Conversation,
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
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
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
import { isTaskArchived } from '@src/components/task-bar/constants';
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
 * A plain task two people hold: the hub has it (`remote`, what assigning to a person makes; a desk's ticket is
 * always shared, and on the hub itself nothing is `remote`) and I did not give it to myself. One I gave myself is my own task, even when the hub holds it.
 */
export const isSharedPlainTask = (task: Task) => (!!task.remote || !!task.desk_id) && !isSelfAssigned(task);

/**
 * Of the open plain tasks, the ones not shared ({@link isSharedPlainTask}) that are mine to do: assigned to me ("Task it",
 * the board) or to nobody. One with another assignee, an agent's (delegated) or a group's member row is not.
 */
export function myLocalTasks(tasks: Task[], me: TaskViewer): Task[] {
  return tasks.filter((task) => isMyLocalTask(task, me) && isOpenTask(task)).sort(byNewestTask);
}

function isMyLocalTask(task: Task, me: TaskViewer): boolean {
  if (isSharedPlainTask(task) || task.parent_id || isDelegatedTask(task)) return false;
  return !taskAssignee(task) || isTaskAssignee(task, me);
}

/** The same visibility as the two open groups, without adding history to their live queries. */
export function myCompletedTasks(tasks: Task[], me: TaskViewer): Task[] {
  return tasks.filter((task) => {
    if (task.status !== TaskStatus.DONE || isTaskArchived(task)) return false;
    if (task.kind === TaskKind.STANDARD && !isSharedPlainTask(task)) return isMyLocalTask(task, me);
    return (
      (task.kind === TaskKind.VIBE || task.kind === TaskKind.STANDARD) &&
      (isTaskReporter(task, me) || isTaskAssignee(task, me))
    );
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

/** A person's task that waits for the person who asked: picked on its status, or an agent's named outcome. */
export function isWaitingForReply(task: Pick<Task, 'status'>): boolean {
  return task.status === TaskStatus.WAITING_REPLY;
}

/**
 * Which open requests wait on ME — the "Needs you" tab, and the number on the button:
 * - asked of me (a person's request, or a desk ticket I picked up), unless I answered and it waits for them;
 * - asked by me (of a person or a desk), when the other side answered (`waiting_reply`) or I hold it myself;
 * - my own task of this machine, always.
 * With `onMe` false, the rest: what waits on the other side, the "Open tasks" tab. A request is in exactly one.
 * A desk ticket nobody picked up has no assignee: it waits on the desk, not on any one of its staff.
 */
export function splitHelpRows(
  rows: VibeTaskRow[],
  incoming: VibeTaskRow[],
  onMe = true,
): { incoming: VibeTaskRow[]; outgoing: VibeTaskRow[] } {
  return {
    incoming: incoming.filter((row) => needsMe(row, 'incoming') === onMe),
    outgoing: rows.filter((row) => needsMe(row, 'outgoing') === onMe),
  };
}

/** The two tabs, as every surface counts and lists them: the button, its popover and My tasks. */
export function waitsOn({ rows, incoming, local }: Pick<MyVibeTasks, 'rows' | 'incoming' | 'local'>) {
  const me = splitHelpRows(rows, incoming);
  const them = splitHelpRows(rows, incoming, false);
  return {
    me,
    them,
    needs: [...me.incoming, ...me.outgoing, ...local],
    tracked: [...them.incoming, ...them.outgoing],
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

/**
 * The tasks still to do, `isOpenTask` as the server reads it: not in the Done bucket (`archived` is a status
 * older rows carry). Closed tasks are not asked for: they pile up, and every row brings its whole text along.
 */
const openTasks = (name: string, ...clauses: ExpressionNode[]) =>
  new QueryRequest({
    type: Task.type,
    name,
    query: new QueryFilter({
      match: allOf([
        ...clauses,
        new ExpressionNode({
          op: '$NIN',
          operands: ['status', [...ALL_TASK_STATUSES.filter((s) => statusFamily(s) === TaskStatus.DONE), 'archived']],
        }),
      ]),
    }),
  });
const ofKind = (kind: TaskKind) => new ExpressionNode({ op: '$EQ', operands: ['kind', kind] });

// Every project and none: a request does not follow the project on screen.
/** Every task still to do, of any kind. */
export const OPEN_TASKS = openTasks('openTasks');
export const VIBE_HELP_TASKS = openTasks('vibeHelpTasks', ofKind(TaskKind.VIBE));
/** Every plain task still to do. One two people hold ({@link isSharedPlainTask}) waits on one of them like
 *  a help request does; any other waits on me when it is mine ({@link myLocalTasks}). */
export const OPEN_PLAIN_TASKS = openTasks('openPlainTasks', ofKind(TaskKind.STANDARD));
const NO_TASKS: Task[] = [];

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

export interface MyVibeTasks {
  loading: boolean;
  failed: boolean;
  rows: VibeTaskRow[];
  incoming: VibeTaskRow[];
  /** My own tasks of this machine only: all of them wait on me. */
  local: VibeTaskRow[];
  unread: number;
}

/**
 * The "Ask for help" button's state: every open help task I opened or was asked, every plain task I share
 * with someone (a desk ticket is one: the hub's task for it), and my own tasks of this machine, in any project
 * or none, each task with its conversation's unread count. Live: a new reply, a read, an assignment, a
 * pickup or a close repaints it.
 */
export function useMyVibeTasks(): MyVibeTasks {
  const started = useAfterPrimaryContent();
  const {
    data: help = NO_TASKS,
    isLoading: loadingHelp,
    isError: failedHelp,
  } = useEntitiesQuery<Task>(VIBE_HELP_TASKS, { enabled: started });
  const {
    data: plain = NO_TASKS,
    isLoading: loadingPlain,
    isError: failedPlain,
  } = useEntitiesQuery<Task>(OPEN_PLAIN_TASKS, { enabled: started });
  const me = useTaskViewer();

  const { open, asked, local } = useMemo(() => pendingTaskGroups(help, plain, me), [help, plain, me]);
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
      loading: !started || loadingHelp || loadingPlain,
      failed: failedHelp || failedPlain,
      rows: mine.rows,
      incoming: theirs.rows,
      local: own.rows,
      unread: mine.unread + theirs.unread + own.unread,
    };
  }, [open, asked, local, conversations, started, loadingHelp, loadingPlain, failedHelp, failedPlain]);
}

import { useMemo } from 'react';
import { Conversation, normalizeEmail, QueryRequest, Task, TaskKind } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useEntityBatch } from '@src/components/entity-batch/EntityBatchHydrator';
import { byNewestTask, isOpenTask, TaskStatus } from '@src/components/task-bar/task-utils';
import { useMyEmail } from '@src/hooks/use-my-email';
import { taskConversationId } from '@src/hooks/use-task-conversation';

export interface VibeTaskRow {
  task: Task;
  /** The conversation the task was asked in (`Task.origin_conversation`); null when none was sent
   *  (assigned to yourself). */
  conversationId: string | null;
  /** Messages waiting in that conversation — the backend's `Conversation.unread_count`. */
  unread: number;
}

/**
 * My open help tasks, newest first: still going (not done / failed / canceled, not archived) and
 * opened by me. "Opened by me" is the task's `reporter` — assigning stamps the asker's email there —
 * so the helper's received copy (reporter unset, assignee = them) is never listed on their button.
 */
export function openHelpTasks(tasks: Task[], myEmail: string | null): Task[] {
  return tasks
    .filter((task) => !!myEmail && normalizeEmail(task.reporter) === myEmail && isOpenTask(task))
    .sort(byNewestTask);
}

/** Open help tasks someone else asked of me: assigned to me, reported by another person. */
export function incomingHelpTasks(tasks: Task[], myEmail: string | null): Task[] {
  return tasks
    .filter(
      (task) =>
        !!myEmail &&
        normalizeEmail(task.assignee) === myEmail &&
        normalizeEmail(task.reporter) !== myEmail &&
        isOpenTask(task),
    )
    .sort(byNewestTask);
}

/** Each open task with its conversation's waiting messages, and the total — what the button shows. */
export function vibeTaskRows(
  open: Task[],
  conversations: Pick<Conversation, 'id' | 'unread_count'>[],
): { rows: VibeTaskRow[]; unread: number } {
  const unreadById = new Map(conversations.map((c) => [c.id, c.unread_count ?? 0]));
  const rows = open.map((task) => {
    const conversationId = taskConversationId(task);
    return { task, conversationId, unread: conversationId ? (unreadById.get(conversationId) ?? 0) : 0 };
  });
  return { rows, unread: rows.reduce((sum, row) => sum + row.unread, 0) };
}

/** A help task whose last word was the person it is assigned to: it waits for the other side. */
export function isWaitingForReply(task: Pick<Task, 'status'>): boolean {
  return task.status === TaskStatus.WAITING_REPLY;
}

/**
 * Which open requests wait on ME — what the button counts and the "Asked of you" tab lists:
 * - asked of me, unless I replied and it waits for them (`waiting_reply`);
 * - asked by me, when the helper asked me to check the fix or asked a question (`waiting_reply`);
 * - a desk ticket of mine with an unread reply.
 * Everything open, both ways, is the "Open tasks" tab.
 */
export function splitHelpRows<T extends { unread: number }>(
  rows: VibeTaskRow[],
  incoming: VibeTaskRow[],
  tickets: T[],
): { incoming: VibeTaskRow[]; outgoing: VibeTaskRow[]; tickets: T[] } {
  return {
    incoming: incoming.filter((row) => needsMe(row, 'incoming')),
    outgoing: rows.filter((row) => needsMe(row, 'outgoing')),
    tickets: tickets.filter((row) => row.unread > 0),
  };
}

/** One request waits on me: asked of me and it is the helper's turn; asked by me and the helper handed it
 *  back (Fixed / a question), or I hold it myself (I took it back). A message alone is not a turn — it is
 *  the unread count, not the badge. */
export function needsMe(row: VibeTaskRow, direction: 'incoming' | 'outgoing'): boolean {
  if (direction === 'incoming') return !isWaitingForReply(row.task);
  const { assignee, reporter } = row.task;
  return isWaitingForReply(row.task) || (!!assignee && normalizeEmail(assignee) === normalizeEmail(reporter));
}

// Every project and none: a request does not follow the project on screen.
export const VIBE_HELP_TASKS = new QueryRequest({ type: Task.type, name: 'vibeHelpTasks', query: { kind: TaskKind.VIBE } });
/** A plain task two people hold (assigned from the board, or from "Task it"): it waits on one of them
 *  like a help request does. `remote` is "the hub has it", which is what assigning to a person makes. */
export const SHARED_PLAIN_TASKS = new QueryRequest({
  type: Task.type,
  name: 'sharedPlainTasks',
  query: { kind: TaskKind.STANDARD, remote: true },
});

const NO_TASKS: Task[] = [];

/**
 * The "Ask for help" button's state: every open help task I opened or was asked, and every plain task
 * I share with someone, in any project or none, each with its conversation's unread count. Live: a new reply, a read, or the helper closing
 * the task repaints it.
 */
export function useMyVibeTasks(): {
  rows: VibeTaskRow[];
  incoming: VibeTaskRow[];
  unread: number;
} {
  const { data: help = NO_TASKS } = useEntitiesQuery<Task>(VIBE_HELP_TASKS);
  const { data: plain = NO_TASKS } = useEntitiesQuery<Task>(SHARED_PLAIN_TASKS);
  const tasks = useMemo(() => [...help, ...plain], [help, plain]);
  const myEmail = useMyEmail();

  const open = useMemo(() => openHelpTasks(tasks, myEmail), [tasks, myEmail]);
  const asked = useMemo(() => incomingHelpTasks(tasks, myEmail), [tasks, myEmail]);
  const conversationIds = useMemo(
    () => [...open, ...asked].map((task) => task.origin_conversation).filter((id): id is string => !!id),
    [open, asked],
  );
  const conversations = useEntityBatch<Conversation>(Conversation.type, conversationIds);

  return useMemo(() => {
    const mine = vibeTaskRows(open, conversations);
    const theirs = vibeTaskRows(asked, conversations);
    return { rows: mine.rows, incoming: theirs.rows, unread: mine.unread + theirs.unread };
  }, [open, asked, conversations]);
}

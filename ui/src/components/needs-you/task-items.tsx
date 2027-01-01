import { useEffect, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ArrowDownLeft, ArrowUpRight, ListTodo } from 'lucide-react';
import { dataContext, Task, type TaskRecapAction, taskAssignee, taskReporter } from '@sdk';
import { needsDoneMessage, saveTaskStatus } from '@src/components/conversation/task-it';
import { recapState } from '@src/components/my-tasks/recap-state';
import { statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import { useMyRequests } from '@src/hooks/use-my-requests';
import type { HelpDirection, VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import type { NeedsYouAnswer, NeedsYouItem } from './item';
import { dueFirst, putOff, type Marks } from './use-marks';
import { useSay } from './use-say';

const LOOK = {
  incoming: { icon: ArrowDownLeft, color: 'text-sky-500' },
  outgoing: { icon: ArrowUpRight, color: 'text-green-500' },
  local: { icon: ListTodo, color: 'text-muted-foreground' },
} as const;

/** What changes a task: its status, its owner, a message in its conversation. */
const changeOf = ({ task }: VibeTaskRow) => {
  const owner = taskAssignee(task);
  return `${task.status}|${owner?.user_id || owner?.email || ''}|`;
};

/** A person as a recap names them: an email, or a user id. */
const personOf = (ref: string) => (ref.includes('@') ? { email: ref } : { user_id: ref });

/** The recaps this window asked for, one per change of a task. */
const asked = new Set<string>();

/**
 * The tasks that wait on the person (`useMyRequests().needs`). Each is said by its recap, with the recap's actions; a
 * task with none yet by who asked and its status. A recap that is missing or out of date is written by itself.
 */
export function useTaskItems(marks: Marks, now: Date) {
  const { t } = useLingui();
  const navigation = useNavigationActions();
  const people = useTaskPeople();
  const say = useSay();
  const { needs: waits, tracked, incoming, rows } = useMyRequests();
  // One its reminder brought back is listed though it waits on someone else by now.
  const needs = useMemo(
    () => [...waits, ...tracked.filter(({ task }) => marks.get(`${Task.type}-${task.id}`)?.due)],
    [waits, tracked, marks],
  );

  const shown = useMemo(
    () =>
      needs.flatMap((row) => {
        const target = `${Task.type}-${row.task.id}`;
        const mark = marks.get(target);
        const change = changeOf(row);
        // While its conversation's count loads, what was put off stays off.
        const loading = row.messages === undefined && !!mark?.basis?.startsWith(change);
        const basis = loading ? (mark?.basis ?? '') : `${change}${row.messages ?? 0}`;
        if (mark?.hides(basis, now)) return [];
        return [{ row, target, basis, state: recapState(row.task, row.messages).state }];
      }),
    [needs, marks, now],
  );

  useEffect(() => {
    if (!dataContext.caps.terminals) return;
    for (const { row, basis, state } of shown) {
      const change = `${row.task.id}|${basis}`;
      if ((state !== 'never' && state !== 'stale') || asked.has(change)) continue;
      asked.add(change);
      void row.task.startRecap().catch((err: unknown) => console.error('[needs-you] recap of task', row.task.id, err));
    }
  }, [shown]);

  const items = useMemo(() => {
    const directionOf = (row: VibeTaskRow): HelpDirection =>
      incoming.includes(row) ? 'incoming' : rows.includes(row) ? 'outgoing' : 'local';

    /** The recap's action, applied as its own card does: what it says, then the owner, then the status. */
    const apply = async ({ task, conversationId }: VibeTaskRow, action: TaskRecapAction) => {
      if (action.message && conversationId) await say(conversationId, action.message);
      if (action.assignee) await task.assign(personOf(action.assignee), { notify: false });
      if (action.status) await saveTaskStatus(task, action.status);
    };

    const answersTo = ({ row, state }: (typeof shown)[number]): NeedsYouAnswer[] => {
      const { task, conversationId } = row;
      const actions = state === 'current' || state === 'checking' ? (task.recap?.recap.actions ?? []) : [];
      if (actions.length > 0) {
        return actions.map((action) => ({
          label: action.label,
          title: [
            action.message,
            action.assignee && t`Assign to ${people.name(personOf(action.assignee))}`,
            action.status && statusLabel(action.status),
          ]
            .filter(Boolean)
            .join('\n'),
          run: () => apply(row, action),
        }));
      }
      const line = needsDoneMessage(task, people.me) ? t`Done as asked.` : '';
      return [
        ...(task.status === TaskStatus.TO_DO
          ? [
              {
                label: t`Start it`,
                title: t`Mark it in progress`,
                run: () => saveTaskStatus(task, TaskStatus.IN_PROGRESS),
              },
            ]
          : []),
        {
          label: t`Done`,
          title: line ? t`Say "${line}" and close the task` : t`Close the task`,
          run: async () => {
            if (line && conversationId) await say(conversationId, line);
            await saveTaskStatus(task, TaskStatus.DONE);
          },
        },
      ];
    };

    const listed = shown.map((waits): NeedsYouItem => {
      const { row, target, basis } = waits;
      const { task, conversationId } = row;
      const name = task.title || t`Untitled request`;
      const direction = directionOf(row);
      const { icon: Icon, color } = LOOK[direction];
      const asker = direction === 'incoming' ? people.label(taskReporter(task)) : task.sender_name;
      const from = direction === 'outgoing' ? people.label(taskAssignee(task)) : asker ? t`From ${asker}` : '';
      return {
        key: task.id,
        mark: (
          <span
            className="flex"
            title={{ incoming: t`Asked of you`, outgoing: t`You asked`, local: t`Your task` }[direction]}
            data-direction={direction}
          >
            <Icon className={`h-3.5 w-3.5 ${color}`} />
          </span>
        ),
        projectId: task.project_id,
        name,
        line: task.recap?.recap.summary || [from, statusLabel(task.status)].filter(Boolean).join(' · '),
        when: formatTimeAgoShort(task.updated_date),
        // The hub keeps no task file, so its task page is empty: there it opens the conversation.
        open: () =>
          navigation.openDock(
            !dataContext.caps.localFiles && conversationId
              ? DockPointer.forConversation(conversationId)
              : DockPointer.forTasks(task.id),
          ),
        answers: answersTo(waits),
        reply: conversationId ? (text) => say(conversationId, text) : undefined,
        ...(dataContext.caps.localFiles ? putOff(marks, target, basis, { name }) : {}),
      };
    });
    return dueFirst(listed);
  }, [shown, marks, incoming, rows, people, say, navigation, t]);

  /** The conversations of all of them, put off or not: their messages are not listed again. */
  const conversationIds = useMemo(() => needs.flatMap((row) => row.conversationId ?? []), [needs]);
  return { items, conversationIds };
}

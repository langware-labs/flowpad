import { useMemo } from 'react';
import { MessageSquare } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { isTaskAssignee, type Task, taskAssignee, TaskKind, taskReporter, type TaskViewer } from '@sdk';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { byNewestTask, isDelegatedTask, isOpenTask, taskOwner } from '@src/components/task-bar/task-utils';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { TaskItIcon, type TaskPeople, TaskStatusSwitch, useTaskAccess } from './task-it';

/** Every task, once: open ones assigned to me first, then the other open ones, then the closed ones. */
function orderConversationTasks(tasks: Task[], me: TaskViewer): Task[] {
  const rank = (task: Task) => (!isOpenTask(task) ? 2 : isTaskAssignee(task, me) ? 0 : 1);
  return [...tasks].sort((a, b) => rank(a) - rank(b) || byNewestTask(a, b));
}

/**
 * Every task of one conversation — the header's Tasks dialog. One flat card per task: its title opens
 * it, its status switch sets it, "Show in conversation" selects the message it was made from.
 */
export function ConversationTasksPanel({
  tasks,
  onShowMessage,
  onOpen,
}: {
  tasks: Task[];
  /** Select a message in the conversation (the one a task was made from). */
  onShowMessage: (messageId: string) => void;
  /** The title went to the task (the dialog closes). */
  onOpen: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { me, name } = useTaskPeople();
  const shown = useMemo(() => orderConversationTasks(tasks, me), [tasks, me]);
  const menuPeople = useMemo(() => ({ me: me?.email, cloudUserId: me?.user_id }), [me]);

  if (shown.length === 0) {
    return (
      <p className="p-3 text-xs italic text-muted-foreground/70">
        <Trans>No tasks yet — "Task it" on a message makes one.</Trans>
      </p>
    );
  }
  return (
    <ul className="flex flex-col gap-1 p-2" data-testid="conversation-tasks-panel">
      {shown.map((task) => {
        const reporter = name(taskReporter(task));
        const owner = task.kind === TaskKind.GROUP ? taskOwner(task) : name(taskAssignee(task));
        const people = [reporter && t`Reported by: ${reporter}`, owner && t`Owner: ${owner}`]
          .filter(Boolean)
          .join(' · ');
        return (
          <li
            key={task.id}
            className={cn('flex flex-col gap-2 rounded-md bg-muted/40 p-2', !isOpenTask(task) && 'opacity-60')}
            data-testid="conversation-task-row"
          >
            <div className="flex items-start gap-2">
              <TaskItIcon className="mt-0.5 h-4 w-4 shrink-0 text-violet-500" />
              <span className="min-w-0 flex-1">
                <button
                  type="button"
                  onClick={() => {
                    navigation.openDock(task.dockPointer);
                    onOpen();
                  }}
                  className="line-clamp-2 text-start text-sm font-medium text-foreground hover:underline"
                  title={t`Open task`}
                  data-testid="conversation-task-open"
                >
                  {task.title || t`Task`}
                </button>
                {people && <span className="block truncate text-xs text-muted-foreground">{people}</span>}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 ps-6">
              <TaskStatus task={task} people={menuPeople} />
              {task.messageId && (
                <button
                  type="button"
                  onClick={() => onShowMessage(task.messageId!)}
                  className="ms-auto inline-flex items-center gap-1 text-xs text-blue-400 hover:underline"
                  data-testid="conversation-task-show-message"
                >
                  <MessageSquare className="h-3 w-3" aria-hidden />
                  <Trans>Show in conversation</Trans>
                </button>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** The task's status as the one-click switch. A shared task asks the hub who may edit it, as `TaskMenus` does. */
function TaskStatus({ task, people }: { task: Task; people: TaskPeople }) {
  return task.remote && !isDelegatedTask(task) ? (
    <SharedTaskStatus task={task} people={people} />
  ) : (
    <TaskStatusSwitch task={task} />
  );
}

function SharedTaskStatus({ task, people }: { task: Task; people: TaskPeople }) {
  const access = useTaskAccess(task, people);
  return <TaskStatusSwitch task={task} readOnly={!access.canEdit} />;
}

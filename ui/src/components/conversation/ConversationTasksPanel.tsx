import { useMemo, useState } from 'react';
import { ArrowUpRight, ChevronDown, ChevronRight, MessageSquare } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { isTaskAssignee, type Task, taskAssignee, TaskKind, taskReporter, type TaskViewer } from '@sdk';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { byNewestTask, isOpenTask, taskOwner } from '@src/components/task-bar/task-utils';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { TaskItIcon, TaskMenus, TaskStatusChip } from './task-it';

/** A quiet text action in an open row's details. */
const DETAIL_ACTION = 'inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground';

/** Every task, once: open ones assigned to me first, then the other open ones, then the closed ones. */
function orderConversationTasks(tasks: Task[], me: TaskViewer): Task[] {
  const rank = (task: Task) => (!isOpenTask(task) ? 2 : isTaskAssignee(task, me) ? 0 : 1);
  return [...tasks].sort((a, b) => rank(a) - rank(b) || byNewestTask(a, b));
}

/**
 * Every task of one conversation — the header's Tasks dialog. A row opens its
 * details in place: what it is about, its status and its owner (both act), and
 * "Open task" for the rest. "Message" selects the message it was made from.
 */
export function ConversationTasksPanel({
  tasks,
  onShowMessage,
  onOpen,
}: {
  tasks: Task[];
  /** Select a message in the conversation (the one a task was made from). */
  onShowMessage: (messageId: string) => void;
  /** "Open task" went to the task (the dialog closes). */
  onOpen: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { me, name } = useTaskPeople();
  const shown = useMemo(() => orderConversationTasks(tasks, me), [tasks, me]);
  const [openId, setOpenId] = useState<string | null>(null);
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
        const open = openId === task.id;
        const Caret = open ? ChevronDown : ChevronRight;
        const description = open && task.descriptionPlainText?.trim();
        return (
          <li
            key={task.id}
            className={cn('rounded-md', open ? 'bg-muted/40' : 'hover:bg-muted/50', !isOpenTask(task) && 'opacity-60')}
            data-testid="conversation-task-row"
          >
            <div className="flex items-center gap-2 px-2 py-2">
              <button
                type="button"
                onClick={() => setOpenId(open ? null : task.id)}
                aria-expanded={open}
                className="flex min-w-0 flex-1 items-center gap-2 text-start"
                title={open ? t`Hide details` : t`Show details`}
              >
                <Caret className="h-3.5 w-3.5 shrink-0 text-muted-foreground rtl:-scale-x-100" aria-hidden />
                <TaskItIcon className="h-4 w-4 shrink-0 text-violet-500" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-foreground">{task.title || t`Task`}</span>
                  {people && <span className="block truncate text-xs text-muted-foreground">{people}</span>}
                </span>
              </button>
              {!open && task.messageId && (
                <button
                  type="button"
                  onClick={() => onShowMessage(task.messageId!)}
                  className="shrink-0 text-muted-foreground hover:text-foreground"
                  title={t`Show the message it was made from`}
                  data-testid="conversation-task-message"
                >
                  <MessageSquare className="h-3.5 w-3.5" />
                </button>
              )}
              {!open && <TaskStatusChip status={task.status} />}
            </div>
            {open && (
              <div className="flex flex-col gap-2 px-2 pb-2 ps-8" data-testid="conversation-task-details">
                {description && (
                  <p className="max-h-32 overflow-y-auto whitespace-pre-wrap text-xs text-muted-foreground">
                    {description}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-1.5">
                  <TaskMenus task={task} people={menuPeople} />
                  <div className="ms-auto flex items-center gap-3">
                    {task.messageId && (
                      <button
                        type="button"
                        onClick={() => onShowMessage(task.messageId!)}
                        className={DETAIL_ACTION}
                        data-testid="conversation-task-show-message"
                      >
                        <MessageSquare className="h-3 w-3" aria-hidden />
                        <Trans>Show in conversation</Trans>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        navigation.openDock(task.dockPointer);
                        onOpen();
                      }}
                      className={DETAIL_ACTION}
                      data-testid="conversation-task-open"
                    >
                      <Trans>Open task</Trans>
                      <ArrowUpRight className="h-3 w-3" aria-hidden />
                    </button>
                  </div>
                </div>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

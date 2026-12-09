import { useMemo } from 'react';
import { MessageSquare } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { normalizeEmail, type Task } from '@sdk';
import { byNewestTask, isOpenTask, taskOwner } from '@src/components/task-bar/task-utils';
import { useMyEmail } from '@src/hooks/use-my-email';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { nameFromEmail } from './participant-display';
import { TaskItIcon, TaskStatusChip } from './task-it';

/** Every task, once: open ones assigned to me first, then the other open ones, then the closed ones. */
function orderConversationTasks(tasks: Task[], me: string | null): Task[] {
  const rank = (task: Task) => (!isOpenTask(task) ? 2 : !!me && normalizeEmail(task.assignee) === me ? 0 : 1);
  return [...tasks].sort((a, b) => rank(a) - rank(b) || byNewestTask(a, b));
}

/**
 * Every task of one conversation — the drawer's Tasks tab and the header's Tasks dialog. A row opens its
 * task; "Message" selects the message it was made from.
 */
export function ConversationTasksPanel({
  tasks,
  onShowMessage,
  onOpen,
}: {
  tasks: Task[];
  /** Select a message in the conversation (the one a task was made from). */
  onShowMessage?: (messageId: string) => void;
  /** After a row opened its task (the dialog closes). */
  onOpen?: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const me = useMyEmail();
  const shown = useMemo(() => orderConversationTasks(tasks, me), [tasks, me]);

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
        const reporter = nameFromEmail(task.reporter);
        const owner = taskOwner(task);
        const people = [
          reporter && t`Reported by: ${reporter}`,
          owner && t`Owner: ${owner.includes('@') ? nameFromEmail(owner) : owner}`,
        ]
          .filter(Boolean)
          .join(' · ');
        return (
          <li
            key={task.id}
            className={cn(
              'flex items-center gap-2 rounded-md px-2 py-2 hover:bg-muted/50',
              !isOpenTask(task) && 'opacity-60',
            )}
            data-testid="conversation-task-row"
          >
            <button
              type="button"
              onClick={() => {
                navigation.openDock(task.dockPointer);
                onOpen?.();
              }}
              className="flex min-w-0 flex-1 items-center gap-2 text-start"
              title={t`Open task`}
            >
              <TaskItIcon className="h-4 w-4 shrink-0 text-violet-500" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-foreground">{task.title || t`Task`}</span>
                {people && <span className="block truncate text-xs text-muted-foreground">{people}</span>}
              </span>
            </button>
            {task.origin_message && onShowMessage && (
              <button
                type="button"
                onClick={() => onShowMessage(task.origin_message!)}
                className="shrink-0 text-muted-foreground hover:text-foreground"
                title={t`Show the message it was made from`}
                data-testid="conversation-task-message"
              >
                <MessageSquare className="h-3.5 w-3.5" />
              </button>
            )}
            <TaskStatusChip status={task.status} />
          </li>
        );
      })}
    </ul>
  );
}

import { useLingui } from '@lingui/react/macro';
import { isTaskAssignee, type Task, taskAssignee, TaskKind, taskReporter, type TaskViewer } from '@sdk';
import { buttonVariants } from '@src/components/ui/button';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { statusFamily, TaskStatus } from '@src/components/task-bar/task-utils';
import {
  TaskMenus,
  TaskOpenChip,
  type TaskPeople,
  TaskStatusSwitch,
  useConversationTasks,
} from '@src/components/conversation/task-it';
import { QuickWorkerButton } from '@src/components/workers/ContextWorkerToolbar';
import type { WorkerType } from '@src/components/workers/worker-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';

type Turn = 'mine' | 'theirs' | 'done';

/** Whose move a help task waits on, seen from me: the helper moves while it is open, the asker while it waits. */
export function helpTurn(task: Pick<Task, 'status' | 'assignee_id' | 'assignee'>, me: TaskViewer): Turn {
  if (statusFamily(task.status) === TaskStatus.DONE) return 'done';
  const helperTurn = task.status !== TaskStatus.WAITING_REPLY;
  const iAmHelper = isTaskAssignee(task, me);
  return helperTurn === iAmHelper ? 'mine' : 'theirs';
}

/** The chip beside a conversation's title: whose move it is. */
export function HelpTurnChip({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const { me, name } = useTaskPeople();
  const tasks = useConversationTasks(conversationId);
  const help = tasks.find((task) => task.kind === TaskKind.VIBE);
  if (!help) return null;
  const turn = helpTurn(help, me);
  const other = name(isTaskAssignee(help, me) ? taskReporter(help) : taskAssignee(help));
  const label = turn === 'done' ? t`✓ Request done` : turn === 'mine' ? t`● Your turn` : t`Waiting for ${other}`;
  return (
    <span
      data-testid="help-turn-chip"
      data-turn={turn}
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs',
        turn === 'mine' && 'border-amber-500/40 text-amber-500',
        turn === 'theirs' && 'text-muted-foreground',
        turn === 'done' && 'border-emerald-500/40 text-emerald-500',
      )}
    >
      {label}
    </span>
  );
}

/**
 * The help request's task in one line above the composer: open it, set its status in one click, give it to
 * someone, like any task. The person it was asked of can also start a worker on it, on their turn. Closing it
 * asks them for the line the asker reads (the status control's own prompt).
 */
export function HelpRequestBar({
  conversationId,
  people,
  onLaunchWorker,
}: {
  conversationId: string;
  people?: TaskPeople;
  /** Start a worker on the request; absent where none can start, or one already has it. */
  onLaunchWorker?: (worker: WorkerType) => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { me, name } = useTaskPeople();
  const tasks = useConversationTasks(conversationId);
  const requests = tasks.filter((x) => x.kind === TaskKind.VIBE);
  const asked = requests.filter((x) => isTaskAssignee(x, me));
  const task = asked.find((x) => helpTurn(x, me) === 'mine') ?? asked[0] ?? requests[0];
  const helper = asked.length > 0;
  const turn = task && helpTurn(task, me);
  if (!task) return null;
  const myTurn = helper && turn === 'mine';
  const asker = name(taskReporter(task));

  const note = helper && turn === 'theirs' ? t`Waiting for ${asker}` : '';

  return (
    <div
      className="mx-4 mb-2 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/30 px-3 py-1.5 text-sm"
      data-testid="help-request-bar"
    >
      <TaskOpenChip label={t`Task`} onOpen={() => navigation.openDock(task.dockPointer)} testId="help-task-open" />
      <TaskMenus
        task={task}
        people={people}
        status={(readOnly) => <TaskStatusSwitch task={task} readOnly={readOnly} />}
      />
      {note && (
        <span className="text-xs text-muted-foreground" data-testid="help-request-note">
          {note}
        </span>
      )}
      {myTurn && onLaunchWorker && (
        <QuickWorkerButton
          onLaunch={onLaunchWorker}
          variant="name"
          className={cn(buttonVariants({ size: 'sm', variant: 'outline' }), 'ms-auto')}
          testId="help-launch-worker"
        />
      )}
    </div>
  );
}

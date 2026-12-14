import { useMemo } from 'react';
import { Trans } from '@lingui/react/macro';
import { QueryRequest, Task } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { Button } from '@src/components/ui/button';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { isOpenTask } from '@src/components/task-bar/task-utils';
import { ALL_SCOPE_FILTER } from '@src/lib/scope-filter';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

// The Stream Inbox belongs to no project, so neither does its count: every task, whatever its project.
const ALL_TASKS = new QueryRequest({ type: Task.type, scope: [], query: null, name: 'streamInboxOpenTasks' });

/**
 * Opens the task list, with the number of open tasks across every project and none. Drawn only
 * while there is one. The list opens on the All scope, so it shows what the number counted.
 */
export function OpenTasksButton() {
  const { navigation } = useDockNavigation();
  const { data: tasks = [] } = useEntitiesQuery<Task>(ALL_TASKS);
  const open = useMemo(() => tasks.filter(isOpenTask).length, [tasks]);
  const Icon = iconForType(Task.type);
  if (open === 0) return null;
  return (
    <Button
      variant="outline"
      onClick={() => navigation.openDock(DockPointer.forAssetList(Task.type, { scope: ALL_SCOPE_FILTER }))}
      data-testid="stream-inbox-tasks-button"
    >
      <Icon />
      <Trans>Tasks</Trans>
      <span
        className="rounded-full bg-muted px-1.5 text-xs tabular-nums text-muted-foreground"
        data-testid="stream-inbox-tasks-count"
      >
        {open}
      </span>
    </Button>
  );
}

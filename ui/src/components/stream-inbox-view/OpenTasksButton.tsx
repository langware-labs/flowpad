import { useMemo } from 'react';
import { Trans } from '@lingui/react/macro';
import { Task } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { Button } from '@src/components/ui/button';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { isOpenTask } from '@src/components/task-bar/task-utils';
import { OPEN_TASKS } from '@src/hooks/use-my-vibe-tasks';
import { ALL_SCOPE_FILTER } from '@sdk/utils/scope-filter';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/**
 * Opens the task list, with the number of open tasks across every project and none. Drawn only
 * while there is one. The list opens on the All scope, so it shows what the number counted.
 */
export function OpenTasksButton() {
  const { navigation } = useDockNavigation();
  // The Stream Inbox belongs to no project, so neither does its count: every open task, whatever its project.
  const { data: tasks = [] } = useEntitiesQuery<Task>(OPEN_TASKS);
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

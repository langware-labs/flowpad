import { Maximize2, Plus } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { dataContext, type HelpRequestRow, taskAssignee } from '@sdk';
import { IconButton } from '@src/components/agent-resources/parts';
import { statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { NavBadge } from '@src/components/ui/nav-badge';
import type { VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { HelpRequestList } from './MyHelpRequests';

/** The requests I asked that are still open, whoever they wait on: what the footer's "Ask for help" counts. */
export function OpenRequests({
  rows,
  tickets,
  onLeave,
  onExpand,
  onNew,
}: {
  rows: VibeTaskRow[];
  /** My desk tickets with no task here. */
  tickets: HelpRequestRow[];
  /** Called before anything that leaves the list: it closes. */
  onLeave: () => void;
  onExpand: () => void;
  onNew: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const people = useTaskPeople();
  const leaveFor = (go: () => void) => () => {
    onLeave();
    go();
  };
  return (
    <div className="flex min-h-0 w-80 max-w-full flex-col">
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span className="text-sm font-semibold text-foreground">{t`Your help requests`}</span>
        <NavBadge count={rows.length + tickets.length} className="static px-1" testId="my-open-requests-count" />
        <span className="ms-auto" />
        <IconButton icon={Plus} label={t`New request`} onClick={leaveFor(onNew)} testId="my-open-requests-new" />
        <IconButton icon={Maximize2} label={t`Open My tasks`} onClick={leaveFor(onExpand)} testId="my-open-requests-expand" />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-1">
        {rows.map((row) => (
          <button
            key={row.task.id}
            type="button"
            className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-start text-sm hover:bg-accent"
            // The hub keeps no task file, so its task page is empty: there it opens the conversation.
            onClick={leaveFor(() =>
              navigation.openDock(
                !dataContext.caps.localFiles && row.conversationId
                  ? DockPointer.forConversation(row.conversationId)
                  : DockPointer.forTasks(row.task.id),
              ),
            )}
            data-testid={`my-open-request-${row.task.id}`}
          >
            <span className="min-w-0 flex-1">
              <span className="block truncate">{row.task.title || t`Untitled request`}</span>
              <span className="block truncate text-xs text-muted-foreground">
                {[people.label(taskAssignee(row.task)) || t`No assignee`, statusLabel(row.task.status)].join(' · ')}
              </span>
            </span>
          </button>
        ))}
        <HelpRequestList
          rows={tickets}
          onOpen={(row) => {
            onLeave();
            navigation.openDock(DockPointer.forConversation(row.conversation_id));
          }}
        />
      </div>
    </div>
  );
}

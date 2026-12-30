import { lazy, Suspense, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { type HelpOrigin, PageId, type TypeId } from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { chromeEntityActionClassName } from '@src/components/entity-actions/action-button-styles';
import { NeedsYouList } from '@src/components/needs-you/NeedsYouList';
import { useNeedsYou } from '@src/components/needs-you/use-needs-you';
import { NavBadge } from '@src/components/ui/nav-badge';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useMyRequests } from '@src/hooks/use-my-requests';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useUiActionRequest } from '@src/navigation/ui-actions';
import { ViewType } from '@src/types/ViewType';

const AskForHelpDialog = lazy(() => import('./AskForHelpDialog').then((m) => ({ default: m.AskForHelpDialog })));

/**
 * "Count me in" — the app's SINGLE get-help affordance, in the top bar, marked by
 * the raised-hand figure (the collaborate glyph this replaces; there is no
 * second button beside it). One click, one simple dialog: it creates a TASK,
 * assigns it (so the work lands on the other person's board), and sends them a
 * message carrying the issue plus the task chips and the session transcript.
 *
 * It is also the tasks' "needs you" button: it counts the tasks that wait on me, and while any task of
 * mine is open a click lists those, with "New request" and the way to My tasks beside them.
 */
export function AskForHelpButton({
  projectId,
  sessionTypeId,
  origin,
}: {
  projectId: string | null;
  /** The session on screen — what the diagnostic says the person was in. */
  sessionTypeId: TypeId | null;
  /** Where the ask is made from. */
  origin: HelpOrigin;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [listOpen, setListOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const { tasks } = useNeedsYou();
  const { rows, needs, openCount } = useMyRequests();
  // With nothing on the list, My tasks is still reached from it while a task is open.
  const hasList = needs.length + openCount > 0;
  // "ask someone for help" (smart navigation): the same dialog the button opens.
  useUiActionRequest(['ask-for-help-dialog'], () => setDialogOpen(true));

  const glyph = 'flowpad.person-raised-hand';
  const button = (
    <button
      type="button"
      onClick={hasList ? undefined : () => setDialogOpen(true)}
      title={hasList ? t`Your help requests` : t`Ask someone for help`}
      className={cn(chromeEntityActionClassName, 'relative', hasList && 'text-primary')}
      data-testid="vibe-assign-task"
      data-needs-me={tasks.length}
    >
      <FlowIcon icon={glyph} className="h-5 w-5" />
      <NavBadge count={tasks.length} testId="vibe-help-count" className="-end-1.5 -top-1.5" />
    </button>
  );

  return (
    <>
      {hasList ? (
        <Popover open={listOpen} onOpenChange={setListOpen}>
          <PopoverTrigger asChild>{button}</PopoverTrigger>
          <PopoverContent
            align="end"
            className="flex max-h-[70vh] w-auto max-w-[calc(100vw-16px)] flex-col border-2 border-muted-foreground/60 p-0"
            onOpenAutoFocus={(e) => e.preventDefault()}
            data-testid="vibe-help-tasks"
          >
            <NeedsYouList
              kind="tasks"
              icon={<FlowIcon icon={glyph} className="h-4 w-4" />}
              items={tasks}
              onLeave={() => setListOpen(false)}
              onExpand={() => navigation.openPage(PageId.DESK, ViewType.MY_TASKS)}
              onNew={() => setDialogOpen(true)}
              clicked
            />
          </PopoverContent>
        </Popover>
      ) : (
        button
      )}

      {dialogOpen && (
        <Suspense fallback={null}>
          <AskForHelpDialog
            open={dialogOpen}
            onOpenChange={setDialogOpen}
            projectId={projectId}
            sessionTypeId={sessionTypeId}
            origin={origin}
            openTasks={rows}
            onOpenExisting={(row) => {
              setDialogOpen(false);
              navigation.openDock(
                row.conversationId
                  ? DockPointer.forConversation(row.conversationId)
                  : DockPointer.forTasks(row.task.id),
              );
            }}
          />
        </Suspense>
      )}
    </>
  );
}

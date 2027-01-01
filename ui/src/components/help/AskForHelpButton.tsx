import { lazy, memo, Suspense, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { type HelpOrigin, PageId, type TypeId } from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { chromeEntityActionClassName } from '@src/components/entity-actions/action-button-styles';
import { NeedsYouList } from '@src/components/needs-you/NeedsYouList';
import { useNeedsYou } from '@src/components/needs-you/use-needs-you';
import { NavBadge } from '@src/components/ui/nav-badge';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { rereadMyRequests, useMyRequests } from '@src/hooks/use-my-requests';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { isHubOnly } from '@src/navigation/hub-runtime';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useUiActionRequest } from '@src/navigation/ui-actions';
import { ViewType } from '@src/types/ViewType';
import { OpenRequests } from './OpenRequests';

const AskForHelpDialog = lazy(() => import('./AskForHelpDialog').then((m) => ({ default: m.AskForHelpDialog })));

/**
 * "Count me in" — the app's get-help affordance: the raised-hand figure in the top bar and the words "Ask for
 * help" in the footer (`asText`), one button in two looks. One click, one simple dialog: it creates a TASK,
 * assigns it (so the work lands on the other person's board), and sends them a
 * message carrying the issue plus the task chips and the session transcript.
 *
 * It is also the tasks' "needs you" button: it counts the tasks that wait on me, and while any task of
 * mine is open a click lists those, with "New request" and the way to My tasks beside them.
 *
 * `asText` is the footer's: the same dialog behind words. Its number is how many requests of mine are open, so it
 * goes up with every request asked, and a click lists those (`OpenRequests`).
 */
export function AskForHelpButton(props: AskForHelpButtonProps) {
  const { navigation } = useDockNavigation();
  return <HelpButton {...props} navigation={navigation} />;
}

interface AskForHelpButtonProps {
  projectId: string | null;
  /** The session on screen — what the diagnostic says the person was in. */
  sessionTypeId: TypeId | null;
  /** Where the ask is made from. */
  origin: HelpOrigin;
  /** The footer's look: words and my open requests, instead of the icon and what waits on me. */
  asText?: boolean;
}

/** Draws nothing of the address, so a navigation that keeps the session does not draw it. */
const HelpButton = memo(function HelpButton({
  projectId,
  sessionTypeId,
  origin,
  asText = false,
  navigation,
}: AskForHelpButtonProps & { navigation: NavigationActions }) {
  const { t } = useLingui();
  const [listOpen, setListOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const { tasks } = useNeedsYou();
  const { rows, needs, tickets, openCount } = useMyRequests();
  const asked = rows.length + tickets.length;
  // With nothing on the icon's list, My tasks is still reached from it while a task is open.
  const hasList = asText ? asked > 0 : needs.length + openCount > 0;
  // "ask someone for help" (smart navigation): the same dialog the button opens, from the one that is always there.
  useUiActionRequest(asText ? [] : ['ask-for-help-dialog'], () => setDialogOpen(true));
  const onDialogOpenChange = (open: boolean) => {
    setDialogOpen(open);
    if (!open) void rereadMyRequests();
  };
  const myTasksPage = isHubOnly() ? PageId.HUB : PageId.DESK;

  const askAnew = hasList ? undefined : () => setDialogOpen(true);
  const glyph = 'flowpad.person-raised-hand';
  const button = asText ? (
    <button
      type="button"
      onClick={askAnew}
      title={hasList ? t`Your help requests` : t`Ask someone for help`}
      className="flex shrink-0 items-center gap-1 rounded-sm px-1.5 text-[10px] text-foreground/75 hover:bg-accent hover:text-foreground"
      data-testid="footer-ask-for-help"
    >
      <Trans>Ask for help</Trans>
      <NavBadge
        count={asked}
        glowOnIncrease
        className="static bg-primary text-primary-foreground"
        testId="footer-help-count"
      />
    </button>
  ) : (
    <button
      type="button"
      onClick={askAnew}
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
            data-testid={asText ? 'my-open-requests' : 'vibe-help-tasks'}
          >
            {asText ? (
              <OpenRequests
                rows={rows}
                tickets={tickets}
                onLeave={() => setListOpen(false)}
                onExpand={() => navigation.openPage(myTasksPage, ViewType.MY_TASKS, 'open')}
                onNew={() => setDialogOpen(true)}
              />
            ) : (
              <NeedsYouList
                kind="tasks"
                icon={<FlowIcon icon={glyph} className="h-4 w-4" />}
                items={tasks}
                onLeave={() => setListOpen(false)}
                onExpand={() => navigation.openPage(myTasksPage, ViewType.MY_TASKS)}
                onNew={() => setDialogOpen(true)}
                clicked
              />
            )}
          </PopoverContent>
        </Popover>
      ) : (
        button
      )}

      {dialogOpen && (
        <Suspense fallback={null}>
          <AskForHelpDialog
            open={dialogOpen}
            onOpenChange={onDialogOpenChange}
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
});

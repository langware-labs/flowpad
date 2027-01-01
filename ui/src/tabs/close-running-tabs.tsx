import { Plural, Trans } from '@lingui/react/macro';
import type { ReactElement, ReactNode } from 'react';
import { Tab, tabForDockKey, tabManager, ViewType, type TabRuntime } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { cleanupTab, closeTabWithLifecycle, closeTabsWithLifecycle } from './tab-content-lifecycle';
import { create } from 'zustand';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@src/components/ui/alert-dialog';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';

type Choice = 'hide' | 'stop' | 'cancel';
interface ClosePrompt {
  running: TabRuntime[];
  resolve: (choice: Choice) => void;
}

const useClosePrompt = create<{ prompt: ClosePrompt | null }>(() => ({ prompt: null }));
const pending = new Set<string>();

/**
 * Decide once for the complete group, before changing the URL or starting cleanup.
 *
 * `leave` moves off the closing tabs. When it returns a promise, the tabs close only
 * after it: a refresh in between would reload the old URL, which opens its tab again.
 */
export async function closeFromUI(
  tabs: Tab[],
  leave?: () => void | Promise<void>,
  projectId?: string | null,
): Promise<void> {
  const ids = tabs.map((tab) => tab.id);
  if (!ids.length || ids.some((id) => pending.has(id))) return;
  for (const id of ids) pending.add(id);
  const stillOpen = () => {
    const open = new Set(tabManager.getSnapshot().map((tab) => tab.id));
    return ids.every((id) => open.has(id));
  };
  try {
    const mayRun = tabs.some(
      (tab) =>
        tab.target_type === 'agentic_process' ||
        tab.target_type === 'shell' ||
        tab.dockPointer?.viewType === ViewType.VIBE,
    );
    // An idle session closes without a question; only work in progress asks.
    const running = mayRun ? (await Tab.previewClose(ids)).filter((row) => row.working) : [];
    if (!stillOpen() || useClosePrompt.getState().prompt) return;
    const choice = running.length
      ? await new Promise<Choice>((resolve) => useClosePrompt.setState({ prompt: { running, resolve } }))
      : 'hide';
    if (choice === 'cancel' || !stillOpen()) return;

    if (choice === 'stop') {
      // No optimistic navigation, lifecycle change or cleanup until the server
      // has validated every execution generation and committed the close.
      const confirmed = Object.fromEntries(running.map((row) => [row.tab_id, row.generation]));
      if (projectId === undefined) await tabManager.close(tabs[0].id, confirmed);
      else await tabManager.closeMany(ids, projectId, confirmed);
      await leave?.();
      for (const tab of tabs) {
        if (tab.dockPointer) await cleanupTab(new DockPointer(tab.dockPointer), tab, { markClosing: false });
      }
    } else {
      const leaving = leave?.();
      if (leaving) await leaving;
      if (projectId === undefined) await closeTabWithLifecycle(tabs[0]);
      else {
        // Leaving can land on one of these tabs (a home agent resumes its last chat): that one stays open.
        const landed = leaving ? tabForDockKey(tabs, NavigationActions.currentBrowserDock().tabHash) : null;
        await closeTabsWithLifecycle(tabs.filter((tab) => tab !== landed), projectId);
      }
    }
    await tabManager.refresh();
  } catch (error) {
    console.error('Could not close tabs', error);
    if (!useClosePrompt.getState().prompt) useClosePrompt.setState({ prompt: { running: [], resolve: () => {} } });
    void tabManager.refresh().catch(() => undefined);
  } finally {
    for (const id of ids) pending.delete(id);
  }
}

function WithTooltip({ text, children }: { text: ReactNode; children: ReactElement }) {
  return (
    <Tooltip>
      {/* The dialog focuses Cancel when it opens; after a mouse click that must not pop its tooltip. */}
      <TooltipTrigger asChild onFocus={(e) => !e.currentTarget.matches(':focus-visible') && e.preventDefault()}>
        {children}
      </TooltipTrigger>
      <TooltipContent>{text}</TooltipContent>
    </Tooltip>
  );
}

export function CloseRunningTabsDialog() {
  const prompt = useClosePrompt((s) => s.prompt);
  if (!prompt) return null;
  const choose = (choice: Choice) => {
    useClosePrompt.setState({ prompt: null });
    prompt.resolve(choice);
  };
  const failed = !prompt.running.length;
  return (
    <AlertDialog open onOpenChange={(open) => !open && choose('cancel')}>
      <AlertDialogContent data-testid="close-running-tabs">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {failed ? (
              <Trans>Couldn't close the tabs</Trans>
            ) : (
              <Plural
                value={prompt.running.length}
                one="This tab still has background work"
                other="These tabs still have background work"
              />
            )}
          </AlertDialogTitle>
          <AlertDialogDescription asChild={!failed}>
            {failed ? (
              <Trans>Review the current sessions and try again.</Trans>
            ) : (
              <ul className="max-h-48 overflow-auto">
                {prompt.running.map((row) => (
                  <li className="break-words" key={row.tab_id}>
                    {row.name}
                  </li>
                ))}
              </ul>
            )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <TooltipProvider delayDuration={300}>
            <WithTooltip text={<Trans>Keep the tab open</Trans>}>
              <AlertDialogCancel>
                <Trans>Cancel</Trans>
              </AlertDialogCancel>
            </WithTooltip>
            {!failed && (
              <>
                <WithTooltip text={<Trans>Stop the work and close the tab</Trans>}>
                  <AlertDialogAction
                    className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                    onClick={() => choose('stop')}
                  >
                    <Trans>Terminate</Trans>
                  </AlertDialogAction>
                </WithTooltip>
                <WithTooltip text={<Trans>Close the tab and let the work continue in the background</Trans>}>
                  <AlertDialogAction onClick={() => choose('hide')}>
                    <Trans>Hide</Trans>
                  </AlertDialogAction>
                </WithTooltip>
              </>
            )}
          </TooltipProvider>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

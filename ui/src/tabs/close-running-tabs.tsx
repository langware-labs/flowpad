import { Trans } from '@lingui/react/macro';
import { Tab, tabManager, ViewType, type TabRuntime } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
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

type Choice = 'hide' | 'stop' | 'cancel';
interface ClosePrompt {
  running: TabRuntime[];
  resolve: (choice: Choice) => void;
}

const useClosePrompt = create<{ prompt: ClosePrompt | null }>(() => ({ prompt: null }));
const pending = new Set<string>();

/** Decide once for the complete group, before changing the URL or starting cleanup. */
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
    const running = mayRun ? await Tab.previewClose(ids) : [];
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
      else await closeTabsWithLifecycle(tabs, projectId);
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
            {failed ? <Trans>Couldn't close the tabs</Trans> : <Trans>Keep these sessions running?</Trans>}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {failed ? (
              <Trans>Review the current sessions and try again.</Trans>
            ) : (
              <Trans>Stopping a session interrupts its work. You can close its tab and keep it running.</Trans>
            )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {!failed && (
          <ul className="max-h-48 overflow-auto text-sm">
            {prompt.running.map((row) => (
              <li className="break-words" key={row.tab_id}>
                {row.name}
              </li>
            ))}
          </ul>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel>
            <Trans>Cancel</Trans>
          </AlertDialogCancel>
          {!failed && (
            <>
              <AlertDialogAction
                className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
                onClick={() => choose('stop')}
              >
                <Trans>Stop and close</Trans>
              </AlertDialogAction>
              <AlertDialogAction onClick={() => choose('hide')}>
                <Trans>Keep running</Trans>
              </AlertDialogAction>
            </>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

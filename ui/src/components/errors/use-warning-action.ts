import { useCallback } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, dataContext, type UserWarning, WARNING_IDS } from '@sdk';
import { openHarnessLoginModal } from '@src/components/harness-login/harness-login-store';
import { openWikiModal } from '@src/components/wiki-tip';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation';
import { errorMessage } from '@src/lib/error-message';
import { notify, runCommand } from '@src/notifications';

/** A worker update: its one action is Install, and it has no page of its own to open. */
const isHarnessUpdate = (warning: UserWarning) => warning.id.startsWith(WARNING_IDS.HARNESS_UPDATE);

/** The prompt of the background run a warning's Install starts; undefined when it has none. */
export const installPrompt = (warning: UserWarning): string | undefined =>
  isHarnessUpdate(warning)
    ? `${warning.message}. ${warning.description ?? ''}\nUpgrade it on this machine now, then run its --version and tell me the version that is installed.`
    : warning.installPrompt && `${warning.message}. ${warning.description ?? ''}\n${warning.installPrompt}`;

/** What an install run is found by. The message carries "from → to", so the next update does not show this one's
 *  finished run. */
export const installTarget = (warning: UserWarning) => `${warning.id}/${warning.message}`;

/** Does what a condition of the app offers: its install (in the background, outside any project), its own button, or
 *  the place it is put right in. */
export function useWarningAction() {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  return useCallback(
    async (warning: UserWarning): Promise<void> => {
      const prompt = installPrompt(warning);
      if (prompt) {
        try {
          const run = await AgenticProcess.launch({
            scratch: true,
            background: true,
            target: installTarget(warning),
            title: warning.message,
            launchPrompt: prompt,
          });
          // The warning is drawn from the version the last check read: read it again when the run ends. Only a
          // worker's version comes from the node status; another warning re-reads its own condition.
          if (isHarnessUpdate(warning)) await dataContext.computeNode?.refreshStatusAfter(run.id);
        } catch (e: unknown) {
          notify.error({
            title: t`Could not start the install`,
            message: errorMessage(e, String(e)),
            forceToast: true,
          });
        }
      } else if (warning.action) await warning.action.onClick();
      // The same command the startup toast's Disable button runs: one path, one set of toasts.
      else if (warning.id === WARNING_IDS.SNIFFER_ACTIVE) runCommand('sniffer.disable', {}, { id: warning.id });
      // Both open the login window: it has the install links of a missing worker and the sign-in of a signed-out one.
      else if (warning.id === WARNING_IDS.NO_HARNESS || warning.id === WARNING_IDS.HARNESS_LOGIN)
        openHarnessLoginModal();
      else if (warning.onClick) warning.onClick();
      else if (warning.wikiPage) openWikiModal(warning.wikiPage);
      // `openTab` carries no pointer, so a warning that names a subview has to go through openDock.
      else if (warning.targetPointer) navigation.openDock(new DockPointer(warning.targetView, warning.targetPointer));
      else navigation.openTab(warning.targetView);
    },
    [navigation, t],
  );
}

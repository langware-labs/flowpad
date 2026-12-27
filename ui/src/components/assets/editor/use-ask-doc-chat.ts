import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, dataContext } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { offersDocChat } from '@src/navigation/content-asset-dock';
import { vibeSessionIdForDock } from '@src/navigation/tab-hosts';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';

/**
 * Sends a prompt about `file`, the document on screen, to the chat beside it: the Vibe it is in, else the one
 * `enterVibe({ doc })` opens. `save` runs first, so the chat reads what the person sees. Undefined where no chat can run.
 */
export function useAskDocChat(file: string, save: () => Promise<void>): ((prompt: string) => Promise<void>) | undefined {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const host = vibeSessionIdForDock(currentDock);
  if (!currentDock || !dataContext.caps.terminals || !(host || offersDocChat(currentDock))) return undefined;

  return async (prompt) => {
    try {
      await save();
      const chatId = host ?? (await navigation.enterVibe({ doc: currentDock }));
      if (!chatId) return;
      const chat = await AgenticProcess.getById<AgenticProcess>(chatId);
      if (!chat) throw new Error(t`The session is no longer open.`);
      await chat.promptOrEnqueue(`${prompt}\nThe document: ${file}`);
    } catch (error) {
      console.error('[doc chat] prompt failed', error);
      notify.error({ title: t`Could not ask the chat`, message: errorMessage(error, t`Try again`) });
    }
  };
}

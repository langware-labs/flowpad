/** One automation's switch, cancel and delete, for a card or a row that offers them in place. */
import { useLingui } from '@lingui/react/macro';
import type { AutomationSummary } from '@sdk';
import { showDeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { useCancelAutomation, useDeleteAutomation, useSetAutomationEnabled } from '@src/hooks/automations/useAutomations';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { useAutomationWords } from './automation-words';

/** An `onError` that says what failed. */
export const failed = (title: string) => (e: Error) =>
  notify.error({ title, message: errorMessage(e, title), forceToast: true });

export function useAutomationControls() {
  const { t } = useLingui();
  const words = useAutomationWords();
  const setEnabled = useSetAutomationEnabled();
  const end = useCancelAutomation();
  const remove = useDeleteAutomation();
  return {
    switching: setEnabled.isPending,
    setOn: (a: AutomationSummary, enabled: boolean) =>
      setEnabled.mutate({ triggerId: a.id, enabled }, { onError: failed(t`Could not change it`) }),
    cancelling: end.isPending,
    cancel: (a: AutomationSummary) => end.mutate(a.id, { onError: failed(t`Could not cancel it`) }),
    /** Asks first. */
    askDelete: (a: AutomationSummary) =>
      showDeleteAssetModal({
        name: a.name,
        description: words.deleteNote(a),
        onConfirm: () => remove.mutateAsync(a.id),
      }),
  };
}

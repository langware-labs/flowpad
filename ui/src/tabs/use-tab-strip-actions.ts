import { AgenticProcess, dataManager, Tab, tabManager, TypeId } from '@sdk';
import type { TabStripProps } from '@src/components/tabs/TabStrip';
import { isTypeIdLikeName } from '@src/components/terminal/rename-rules';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { closeFromUI } from '@src/tabs/close-running-tabs';
import { useTabCloser } from '@src/tabs/tab-close-request';
import { useMemo } from 'react';

type TabStripActions = Pick<
  TabStripProps,
  'onClose' | 'onCloseMany' | 'onRename' | 'onReorderPreview' | 'onReorderCommit' | 'onReorderCancel'
>;

interface TabStripActionsOptions {
  tabByKey: Map<string, Tab>;
  projectId: string | null;
  /** Is this chip's tab the one on screen, so closing it must navigate away? */
  isCurrent: (key: string) => boolean;
  /** Where the user lands when the tab on screen is among `closing`. */
  leave: (closing: Tab[]) => void;
}

/** What a chip does the same way in every strip, global or nested. A strip says only what differs. */
export function useTabStripActions({ tabByKey, projectId, isCurrent, leave }: TabStripActionsOptions): TabStripActions {
  const actions = useMemo((): TabStripActions => {
    const idOf = (key: string | null) => (key && tabByKey.get(key)?.id) || null;
    return {
      onClose: (key) => {
        const tab = tabByKey.get(key);
        if (!tab) return;
        void closeFromUI([tab], () => {
          if (isCurrent(key)) leave([tab]);
        });
      },
      onCloseMany: (keys) => {
        const closing = keys.flatMap((key) => tabByKey.get(key) ?? []);
        void closeFromUI(
          closing,
          () => {
            if (!keys.some(isCurrent)) return undefined;
            leave(closing);
            return NavigationActions.whenSettled();
          },
          projectId,
        );
      },
      onRename: (key, newName) => {
        const tab = tabByKey.get(key);
        if (!tab) return;
        // Confirming a process name also pins it, even when the text is unchanged
        // or resembles an identifier. Automatic title filtering is backend-owned.
        if (tab.target_type !== AgenticProcess.type) {
          if (isTypeIdLikeName(newName)) return;
          if (newName === tab.name?.trim()) return;
        }
        const target = tab.target_type && tab.target_id ? new TypeId(tab.target_type, tab.target_id) : null;
        void tabManager.rename(tab.id, newName).then(async () => {
          const entity = target ? await dataManager.getByTypeId(target).catch(() => null) : null;
          entity?.markEdit();
          void tabManager.refresh();
        });
      },
      // Optimistically predict in the manager; commit through its reorder command,
      // then refresh back to canonical order.
      onReorderPreview: (key, afterKey, beforeKey) => {
        const id = idOf(key);
        if (id) tabManager.previewReorder(id, idOf(afterKey), idOf(beforeKey));
      },
      onReorderCommit: (key, afterKey, beforeKey) => {
        const id = idOf(key);
        if (!id) return;
        void tabManager
          .reorder(id, idOf(afterKey), idOf(beforeKey), projectId)
          .finally(() => void tabManager.refresh());
      },
      onReorderCancel: () => void tabManager.refresh(),
    };
  }, [tabByKey, projectId, isCurrent, leave]);

  // Content asking to close the tab it is shown in closes it the same way the X does.
  useTabCloser(tabByKey, actions.onClose);
  return actions;
}

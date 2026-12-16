import type { ReactNode } from 'react';
import { tabKey, tabManager, Tab } from '@sdk';
import { Monitor } from 'lucide-react';
import { useCallback, useMemo } from 'react';
import { TabStrip, type TabStripItem } from '@src/components/tabs/TabStrip';
import type { DropGap } from '@src/components/tabs/tab-drag-out';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useTabCloser } from '@src/tabs/tab-close-request';
import { tabDock } from '@src/tabs/project-entry';
import { notify } from '@src/notifications';
import { closeTabWithLifecycle } from '@src/tabs/tab-content-lifecycle';
import { useTabStripItems } from '@src/tabs/tab-row-item';
import { useTabLifecycles, useWorkspaceChildren } from '@src/tabs/use-tab-manager';
import { useLingui } from '@lingui/react/macro';

interface WorkspaceChildStripProps {
  /** Rendered at the row's right end — the session's anchor ([Fork] | [modes] [menu]),
   *  so Vibe keeps it in the same top-right corner as Terminal and Chat. */
  trailing?: ReactNode;
  /** The workspace's fixed tab (the vibe display / process tab). Children are the
   *  tabs whose `parent_tab_id` is this tab's id. */
  processTab: Tab | null;
  /** The display's dock pointer — the fixed "Display" chip target. */
  processDock: DockPointer;
}

/**
 * The workspace's own tab strip: a fixed, non-closable "Display" chip followed
 * by the tabs opened from inside the workspace (its children). Mirrors the hub
 * micro-app's fixed "Active" tab. URL-first throughout — a chip click only
 * navigates; active state comes back from the URL (`currentDock.tabHash`).
 *
 * The children are ordinary `Tab` rows nested under the Vibe tab (the global
 * strip shows only top-level tabs); this strip is the workspace-local view of
 * them. Grouping (`parent_tab_id`) is minted by the opener context at the tab
 * chokepoint, and vibe-mode continuity by the navigation layer — so this
 * component stays dumb. The workspace itself closes from its chip in the global
 * strip, and the backend closes its children with it (`Tab.close`).
 */
export function WorkspaceChildStrip({ processTab, processDock, trailing }: WorkspaceChildStripProps) {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();

  // Children = the global list filtered to this display's tab (backend global
  // order preserved by filtering — no separate ordering).
  useTabLifecycles();
  const workspaceChildren = useWorkspaceChildren(processTab?.id);
  const children = tabManager.lifecycle.excludeClosing(workspaceChildren);
  // Every child is a tab — what the agent showed and what the user opened alike.
  const items: TabStripItem[] = useTabStripItems(children);

  const processKey = processDock.tabHash ?? 'workspace-display';
  const activeKey = currentDock?.tabHash ?? '';
  const processActive = activeKey === processKey;

  const childByKey = useMemo(() => {
    const m = new Map<string, Tab>();
    for (const tab of children) m.set(tabKey(tab), tab);
    return m;
  }, [children]);

  const handleSelect = useCallback(
    // The strip carries only children now (the Display is the standalone header
    // below), so a select key is always a child tab.
    (key: string) => {
      const tab = childByKey.get(key);
      if (tab?.dockPointer) navigation.openDock(tab.dockPointer);
    },
    [childByKey, navigation],
  );

  const handleClose = useCallback(
    (key: string) => {
      const tab = childByKey.get(key);
      if (!tab) return; // the Display chip is not closable
      // Closing the active child always returns to the Display (the workspace
      // home), never to an arbitrary sibling.
      if (key === activeKey) navigation.openDock(processDock);
      void closeTabWithLifecycle(tab).finally(() => void tabManager.refresh());
    },
    [childByKey, activeKey, processDock, navigation],
  );

  // Dropped on the global strip: the tab moves there, and the user goes with it.
  const handleDragOut = useCallback(
    (key: string, gap: DropGap) => {
      const tab = childByKey.get(key);
      if (!tab) return;
      const idOf = (chip: string | null) => tabManager.findByDockKey(chip)?.id ?? null;
      void tabManager.moveOut(tab.id, idOf(gap.after), idOf(gap.before)).then(
        (moved) => {
          const dock = tabDock(moved);
          if (dock) navigation.openDock(dock, undefined, { topLevel: true });
        },
        () => notify.error({ title: t`Could not move the tab` }),
      );
    },
    [childByKey, navigation, t],
  );

  // Content asking to close the tab it is shown in closes it the same way the X does.
  useTabCloser(childByKey, handleClose);

  return (
    <div className="flex shrink-0 items-stretch border-b border-border bg-muted/20">
      {/* Fixed, SQUARE Display header — deliberately NOT tab-shaped (no rounded
          chip, a solid right border) so it reads as the persistent surface, not
          a closable tab. The child tab strip begins to its right. */}
      <button
        type="button"
        onClick={() => navigation.openDock(processDock)}
        title={processTab?.name || t`Display`}
        aria-current={processActive ? 'true' : undefined}
        data-testid="workspace-display-tab"
        className={`relative flex h-9 w-9 shrink-0 items-center justify-center border-e border-border transition-colors ${
          processActive
            ? // Match the child tabs' active treatment (TabStrip): raised body
              // surface + shadow + a primary top accent. The narrow square loses
              // a plain bg swap, so it needs the same strong, theme-aware cue.
              'bg-background text-primary shadow-sm'
            : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
        }`}
      >
        {/* Active accent — mirrors the tab chip's top bar so the Display reads
            as the selected tab it is; absolute so it never shifts the icon. */}
        {processActive && <span className="pointer-events-none absolute inset-x-0 top-0 h-0.5 bg-primary" />}
        <Monitor className="h-4 w-4" />
      </button>
      <div className="min-w-0 flex-1">
        <TabStrip
          items={items}
          activeKey={activeKey}
          onSelect={handleSelect}
          onClose={handleClose}
          onDragOut={handleDragOut}
          hideCloseAllButton
          testId="workspace-child-strip"
        />
      </div>
      {trailing && <div className="flex shrink-0 items-center px-2">{trailing}</div>}
    </div>
  );
}

export default WorkspaceChildStrip;

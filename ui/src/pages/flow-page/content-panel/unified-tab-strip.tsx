/**
 * UnifiedTabStrip — the content-panel header strip (docs/tab-management.md).
 *
 * ONE ordered list, backend-owned. The strip renders exactly the tabs the `tab`
 * action returns, in global order, read from the SDK's single `TabManager`.
 * `scope='project'` (default) shows the active project's tabs (the backend
 * exact-scope `filter_for_project` rule, applied client-side); `scope='all'` shows
 * every project's tabs (the developer sessions view). There is no reactive entity
 * query and no second store.
 *
 * URL-first (non-negotiable): a chip click only calls `navigation.*`; the active
 * chip is `currentDock.tabHash`; the loader is the single writer that materializes
 * the Tab. Every chip — terminal or content — is keyed by its `dockPointer.tabHash`,
 * so there is no kind-branching here.
 *
 * The controller is kept ONLY for the surrounding controls: the trailing
 * opener toolbar, the new-tab menu, spawn modals, and the close-shortcut label.
 */
import { closeFromUI } from '@src/tabs/close-running-tabs';
import { setTabFullScreen } from '@src/tabs/tab-full-screen';
import { AgenticProcess, Conversation, dataManager, Project, tabKey, tabManager, Tab, TypeId } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { TabStrip } from '@src/components/tabs/TabStrip';
import { isTypeIdLikeName } from '@src/components/terminal/rename-rules';
import { DockPointer } from '@src/navigation/DockPointer';
import { landAfterClose } from '@src/tabs/project-entry';
import { useTabCloser } from '@src/tabs/tab-close-request';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useNeedsYouSessions } from '@src/store/session-queries';
import { DismissButton } from '@src/components/collapsed-sidebar/NeedsYouDismiss';
import { useStripTabs } from '@src/tabs/tab-row-item';
import { EntityBatchHydrator } from '@src/components/entity-batch/EntityBatchHydrator';
import { useSyncContentTabNames } from '@src/tabs/use-tab-manager';
import { useTerminalStripController } from '@src/tabs/useTerminalStripController';
import React, { useCallback, useEffect, useMemo, useRef } from 'react';
import { useNavigation } from 'react-router';

export interface UnifiedTabStripProps {
  /** `'project'` (default) shows the active project's tabs; `'all'` shows every
   *  project's and Global's tabs (the developer sessions view). */
  scope?: 'project' | 'all';
  /** Off while the strip is kept mounted but not shown: its keys belong to what is on screen. */
  shortcuts?: boolean;
}

export const UnifiedTabStrip: React.FC<UnifiedTabStripProps> = ({ scope = 'project', shortcuts = true }) => {
  const { navigation } = useDockNavigation();
  const { t } = useLingui();
  const controller = useTerminalStripController({ addTabButton: true });

  const projectId = controller.tabsProjectId ?? null;
  // One source: the global `tab` list, filtered to the strip's scope. `'project'`
  // = the active project's exact scope (the backend `filter_for_project` rule),
  // in the backend's global order (preserved by the filter).
  const {
    tabs,
    allTabs,
    tabByKey,
    items: baseItems,
    urlActiveKey,
    activeKey,
    select: handleSelect,
  } = useStripTabs(scope);
  // Keep content-tab chip labels in step with their backing entities (generic
  // entity → tab name mirror; process tabs are projected by the backend FSM).
  useSyncContentTabNames();
  // Every process chip reads its process (the shown-target badge), and a conversation's its conversation (the app's
  // icon): load them in one batch per type instead of one GET per chip.
  const [processIds, conversationIds] = useMemo(
    () =>
      [AgenticProcess.type, Conversation.type].map((type) => [
        ...new Set(tabs.filter((tab) => tab.target_type === type && tab.target_id).map((tab) => tab.target_id as string)),
      ]),
    [tabs],
  );

  // The same list the rail's "Needs you" badge counts, so a chip's dot comes and goes with it.
  const needsYouSessions = useNeedsYouSessions();
  const needsYouById = useMemo(() => new Map(needsYouSessions.map((p) => [String(p.id), p])), [needsYouSessions]);

  // "Open Project" — the footer's project-name shortcut surfaced on the chip
  // menu as a distinguished (emphasized) header entry. Owner-injected so the
  // mapper stays a pure display layer and other strips (e.g. the vibe
  // workspace child strip) don't inherit it. Navigates to the TAB's own
  // project home, URL-first; global (projectless) tabs skip it.
  const items = useMemo(() => {
    const openProjectLabel = t`Open Project`;
    const ProjectIcon = iconForType(Project.type);
    return baseItems.map((base) => {
      // A child URL can highlight its parent. The label and actions belong to the same row.
      const tab = tabByKey.get(base.key);
      const waiting = tab?.target_type === AgenticProcess.type ? needsYouById.get(tab.target_id ?? '') : undefined;
      const item = { ...base, needsYou: !!waiting, cardAction: waiting && <DismissButton process={waiting} /> };
      const projectId = tab?.project_id;
      if (!projectId) return item;
      return {
        ...item,
        contextMenuItems: [
          {
            label: openProjectLabel,
            Icon: ProjectIcon,
            emphasized: true,
            onSelect: () => navigation.openDock(DockPointer.forProject(projectId)),
          },
          ...(item.contextMenuItems ?? []),
        ],
      };
    });
  }, [baseItems, tabByKey, navigation, t, needsYouById]);

  // A tab click navigates URL-first (click → navigate → loader → context). Under
  // load the target route's loader can still be resolving when the user closes
  // that SAME tab (click, then X a moment later) — so the committed `currentDock`
  // (hence `activeKey`) still names the PREVIOUS tab, `handleClose`'s active-close
  // branch is skipped, and the in-flight navigation later commits the URL onto the
  // tab that was just closed (a dead pointer, no self-heal). React-router's data
  // router exposes that in-flight target as `navigation.location`; treat the
  // closing tab as "the one on screen" when it matches EITHER the committed dock
  // OR that pending target, so the close still heals to a surviving tab. Purely
  // additive: with no navigation in flight `pendingActiveKey` is null and the
  // behavior is identical to `key === activeKey`.
  const routerNavigation = useNavigation();
  const pendingActiveKey = useMemo(() => {
    const loc = routerNavigation.location;
    if (!loc) return null;
    try {
      return DockPointer.fromUrl(`${loc.pathname}${loc.search}`).tabHash;
    } catch {
      return null;
    }
  }, [routerNavigation.location]);
  // Keyed on the ON-SCREEN chip, so an ancestor standing in for a child counts:
  // that chip is lit, so its X is persistent rather than hover-revealed, and
  // closing it must navigate away like any other active chip. Otherwise the row
  // soft-closes (`visible=false`, never a delete) while the URL still points at
  // its child, and the child stays filtered out of every strip until the parent
  // is reopened.
  const isCurrentTab = useCallback(
    (key: string) => key !== '' && (key === activeKey || key === pendingActiveKey),
    [activeKey, pendingActiveKey],
  );

  const handleFullScreen = useCallback(
    (key: string) => {
      if (key !== activeKey) handleSelect(key);
      setTabFullScreen(true);
    },
    [activeKey, handleSelect],
  );

  const handlePopout = useCallback(
    (key: string) => {
      const tab = tabByKey.get(key);
      if (!tab?.dockPointer) return;
      navigation.openDockInWindow(tab.dockPointer);
    },
    [tabByKey, navigation],
  );

  const navigateAfterClose = useCallback(
    (closing: Tab[]) => landAfterClose(navigation, closing, projectId, tabs),
    [tabs, projectId, navigation],
  );

  const handleClose = useCallback(
    (key: string) => {
      const tab = tabByKey.get(key);
      if (!tab) return;
      void closeFromUI([tab], () => {
        if (isCurrentTab(key)) navigateAfterClose([tab]);
      });
    },
    [tabByKey, isCurrentTab, navigateAfterClose],
  );

  const handleCloseMany = useCallback(
    (keys: string[]) => {
      const closing = keys.map((k) => tabByKey.get(k)).filter((t): t is Tab => t != null);
      void closeFromUI(closing, () => {
        if (keys.some((k) => isCurrentTab(k))) navigateAfterClose(closing);
      }, projectId);
    },
    [tabByKey, isCurrentTab, navigateAfterClose, projectId],
  );

  const handleRename = useCallback(
    (key: string, newName: string) => {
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
    [tabByKey],
  );

  // Drag-reorder: optimistically predict in the manager; commit through its
  // reorder command, then refresh back to canonical order.
  const handleReorderPreview = useCallback(
    (reorderKey: string, afterKey: string | null, beforeKey: string | null) => {
      const id = tabByKey.get(reorderKey)?.id;
      if (!id) return;
      tabManager.previewReorder(
        id,
        afterKey ? (tabByKey.get(afterKey)?.id ?? null) : null,
        beforeKey ? (tabByKey.get(beforeKey)?.id ?? null) : null,
      );
    },
    [tabByKey],
  );

  const handleReorderCommit = useCallback(
    (reorderKey: string, afterKey: string | null, beforeKey: string | null) => {
      const id = tabByKey.get(reorderKey)?.id;
      if (!id) return;
      const afterId = afterKey ? (tabByKey.get(afterKey)?.id ?? null) : null;
      const beforeId = beforeKey ? (tabByKey.get(beforeKey)?.id ?? null) : null;
      void tabManager.reorder(id, afterId, beforeId, projectId).finally(() => void tabManager.refresh());
    },
    [tabByKey, projectId],
  );

  // Content asking to close the tab it is shown in closes it the same way the X does.
  useTabCloser(tabByKey, handleClose);

  // The on-screen tab closed from OUTSIDE the strip (`flow tab close`, another
  // window): its chip vanishes while the URL still names it. Land where the X would.
  // Skip when a navigation away from `prev` is already in flight — e.g. `enterVibeWithDoc`
  // navigating to the hosted doc and immediately closing the old standalone tab before
  // `loadAgentApp` commits (or `handleClose` navigating before closing). Check both
  // React Router's `pendingActiveKey` and `navigation.pendingDock` because the router's
  // `loading` state arrives a frame late (`skipSubFrameLoading`), so a `tabManager` update
  // can render while `routerNavigation.state` is still `idle`.
  const shownBefore = useRef<string | null>(null);
  useEffect(() => {
    const prev = shownBefore.current;
    shownBefore.current = urlActiveKey && tabByKey.has(urlActiveKey) ? urlActiveKey : null;
    if (!prev || prev !== urlActiveKey) return;
    if (allTabs.some((t) => tabKey(t) === prev)) return; // moved (e.g. nested), not closed
    if (pendingActiveKey && pendingActiveKey !== prev) return;
    const pendingDock = navigation.pendingDock;
    if (pendingDock && pendingDock.tabHash !== prev) return;
    navigateAfterClose([]);
  }, [urlActiveKey, tabByKey, allTabs, pendingActiveKey, navigation, navigateAfterClose]);

  // Keyboard shortcuts (the strip owns them): mod+W close active, mod+T new
  // terminal, mod+PgUp/PgDn cycle. Mac=Ctrl, Windows=Meta, Linux=Alt.
  useEffect(() => {
    const osPlatform: string =
      (navigator as Navigator & { userAgentData?: { platform: string } }).userAgentData?.platform ??
      navigator.userAgent;
    const modKey = /Mac/i.test(osPlatform) ? 'Ctrl' : /Win/i.test(osPlatform) ? 'Meta' : 'Alt';
    if (!shortcuts) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      const mod = modKey === 'Ctrl' ? e.ctrlKey : modKey === 'Meta' ? e.metaKey : e.altKey;
      if (!mod) return;
      if (e.key === 'w' || e.key === 'W') {
        if (!urlActiveKey || !tabByKey.has(urlActiveKey)) return;
        e.preventDefault();
        handleClose(urlActiveKey);
      } else if (e.key === 't' || e.key === 'T') {
        // mod+T = New Terminal, matching the advertised labels. Claude gets no
        // binding: the mod is Ctrl on Mac, and Ctrl+C is terminal interrupt.
        e.preventDefault();
        void controller.handleStartTerminal();
      } else if (e.key === 'PageUp') {
        // Cycling steps relative to the chip the user can SEE lit, so a
        // workspace-child URL cycles from its ancestor instead of dead-ending
        // on a `findIndex` miss.
        e.preventDefault();
        const idx = tabs.findIndex((t) => tabKey(t) === activeKey);
        if (idx > 0) handleSelect(tabKey(tabs[idx - 1]));
      } else if (e.key === 'PageDown') {
        e.preventDefault();
        const idx = tabs.findIndex((t) => tabKey(t) === activeKey);
        if (idx >= 0 && idx < tabs.length - 1) handleSelect(tabKey(tabs[idx + 1]));
      }
    };
    window.addEventListener('keydown', onKey, { capture: true });
    return () => window.removeEventListener('keydown', onKey, { capture: true });
  }, [shortcuts, urlActiveKey, activeKey, tabs, tabByKey, handleClose, handleSelect, controller]);

  return (
    <>
      <EntityBatchHydrator type={AgenticProcess.type} ids={processIds} />
      <EntityBatchHydrator type={Conversation.type} ids={conversationIds} />
      {/* One shape on every tab: pin the desk radius (the Vibe skin's is larger). */}
      <div className="contents" style={STRIP_RADIUS}>
        <TabStrip
          items={items}
          activeKey={activeKey}
          onSelect={handleSelect}
          onClose={handleClose}
          onCloseMany={handleCloseMany}
          onRename={handleRename}
          onPopout={handlePopout}
          onFullScreen={handleFullScreen}
          acceptsDraggedOutTabs
          onReorderPreview={handleReorderPreview}
          onReorderCommit={handleReorderCommit}
          onReorderCancel={() => void tabManager.refresh()}
          newTabMenuItems={controller.newTabMenuItems}
          closeShortcutLabel={controller.closeShortcutLabel}
          trailing={controller.trailing}
        />
      </div>
      {controller.modals}
    </>
  );
};

/** The desk's own radius (index.css `:root`), pinned on the shared strip. */
const STRIP_RADIUS = { '--radius': '0.5rem' } as React.CSSProperties;

export default UnifiedTabStrip;

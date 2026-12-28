import { closeFromUI } from '@src/tabs/close-running-tabs';
import {
  childrenOfTab,
  dataContext,
  displayAncestorForDockKey,
  type DisplayAncestorMatch,
  openTabHashes,
  openTabTargetIds,
  Project,
  projectTabCounts,
  tabManager,
  tabsForProject,
  terminalTabsForScope,
  topLevelTabsForProject,
  type Tab,
  type TabLifecycleEntry,
  type TabScope,
} from '@sdk';
import { useContext } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { useEmbeddedTab } from '@src/tabs/embedded-tab';
import { lastKnownTab } from '@src/tabs/project-entry';
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';

/** Thin React subscription to the SDK's canonical, unscoped tab snapshot. */
export function useAllTabs(): readonly Tab[] {
  const tabs = useSyncExternalStore(tabManager.subscribe, tabManager.getSnapshot, tabManager.getSnapshot);
  useEffect(() => {
    tabManager.start();
  }, []);
  return tabs;
}

/**
 * The current project's known last-active tab ({@link lastKnownTab}), or null.
 * Narrow on purpose: the bar is always mounted, so it re-renders only when THIS
 * answer changes, not on every title/status/stamp in the tab store — and with
 * `enabled` false (not on the home) it never re-renders for tabs at all.
 */
export function useLastKnownTab(enabled: boolean): Tab | null {
  const { project } = useContext();
  const projectId = project?.id ?? null;
  const select = useCallback(
    () => (enabled ? lastKnownTab(tabManager.getSnapshot(), projectId) : null),
    [enabled, projectId],
  );
  const tab = useSyncExternalStore(tabManager.subscribe, select, select);
  useEffect(() => {
    tabManager.start();
  }, []);
  return tab;
}

/** The name of the tab an address has, live; re-renders only when that name changes. */
export function useTabName(tabHash: string | null | undefined): string | null {
  const select = useCallback(() => (tabHash ? (tabManager.findByDockKey(tabHash)?.name ?? null) : null), [tabHash]);
  return useSyncExternalStore(tabManager.subscribe, select, select);
}

/** Top-level tabs in the requested project scope. An explicit null means Global. */
export function useCurrentTabs(projectId?: string | null): Tab[] {
  const tabs = useAllTabs();
  const { project } = useContext();
  const resolvedProjectId = projectId === undefined ? (project?.id ?? null) : projectId;
  return useMemo(
    () => topLevelTabsForProject(tabs, resolvedProjectId),
    [tabs, resolvedProjectId],
  );
}

/**
 * The tab in `tabs` that stands in for the active dock when that dock is a
 * workspace CHILD which `tabs` itself omits — the vibe display showing a
 * document, seen from the global strip (`topLevelTabsForProject` filters
 * children out). Null when no substitution applies.
 *
 * The SDK selector's first guard is the whole safety argument: if the active key
 * already names a tab in this list there is nothing to resolve, so exactly one
 * chip is ever active and `TabStrip`'s single-valued `activeKey` stays honest.
 * The parent is looked up in `tabs`, so scope filtering and a missing or
 * soft-closed parent all degrade to null — today's behavior, never a crash.
 */
export function useAncestorActiveTab(
  tabs: readonly Tab[],
  dockKey: string | null | undefined,
): DisplayAncestorMatch | null {
  const allTabs = useAllTabs();
  return useMemo(() => displayAncestorForDockKey(tabs, allTabs, dockKey), [tabs, allTabs, dockKey]);
}

export function useWorkspaceChildren(parentTabId: string | null | undefined): Tab[] {
  const tabs = useAllTabs();
  return useMemo(
    () => (parentTabId ? childrenOfTab(tabs, parentTabId) : []),
    [tabs, parentTabId],
  );
}

export function useTerminalTabs(
  scope: TabScope = 'project',
  projectId?: string | null,
): Tab[] {
  const tabs = useAllTabs();
  // A framed view (forkit's terminal) runs only its own, unsaved tab — never the user's other terminals.
  const embedded = useEmbeddedTab();
  const resolvedProjectId = projectId === undefined ? (dataContext.project?.id ?? null) : projectId;
  return useMemo(
    () => (embedded ? [embedded] : terminalTabsForScope(tabs, scope, resolvedProjectId)),
    [embedded, tabs, scope, resolvedProjectId],
  );
}

export function useOpenTabHashes(): Set<string> {
  const tabs = useAllTabs();
  return useMemo(() => openTabHashes(tabs), [tabs]);
}

export function useOpenTabTargetIds(): Set<string> {
  const tabs = useAllTabs();
  return useMemo(() => openTabTargetIds(tabs), [tabs]);
}

export function useTabLifecycle(key: string | null | undefined): TabLifecycleEntry | null {
  const lifecycles = useSyncExternalStore(
    tabManager.lifecycle.subscribe,
    tabManager.lifecycle.getSnapshot,
    tabManager.lifecycle.getSnapshot,
  );
  return key ? (lifecycles.get(key) ?? null) : null;
}

export function useTabLifecycles(): ReadonlyMap<string, TabLifecycleEntry> {
  return useSyncExternalStore(
    tabManager.lifecycle.subscribe,
    tabManager.lifecycle.getSnapshot,
    tabManager.lifecycle.getSnapshot,
  );
}

export type BucketState = 'loading' | 'live' | 'missing';

export interface TabProjectBucket {
  projectId: string;
  project: Project | null;
  state: BucketState;
  tabCount: number;
  recover: () => Promise<Project | null>;
  /** Close EVERY open tab carrying this `project_id`, emptying the bucket so it
   *  drops out of the menu. Resolves once the backend has durably acknowledged.
   *
   *  The set closed is a superset of what `tabCount` advertises: the count comes
   *  from `projectTabCounts`, which skips a tab whose target IS the project (its
   *  own landing chip). Closing must still take that one, or clearing a project
   *  would leave an invisible row behind — filtered from the count, so the
   *  bucket vanishes from the menu while the tab lives on.
   *
   *  For the current scope, pass a navigation callback to run after confirmation. */
  closeAll: (beforeClose?: () => Promise<void>) => Promise<void>;
}

export interface UseTabProjectBucketsResult {
  buckets: TabProjectBucket[];
  globalTabCount: number;
  /** Close every project-less tab — a bucket's `closeAll` for the Global
   *  scope. Navigation runs only after the user chooses to close. */
  closeGlobal: TabProjectBucket['closeAll'];
}

export function useTabProjectBuckets(): UseTabProjectBucketsResult {
  const tabs = useAllTabs();
  const started = useAfterPrimaryContent();
  const { grouped, globalTabCount } = useMemo(() => {
    const { counts, globalTabCount: globalCount } = projectTabCounts(tabs);
    return { grouped: Array.from(counts.entries()), globalTabCount: globalCount };
  }, [tabs]);
  const [status, setStatus] = useState<ReadonlyMap<string, BucketState>>(() => new Map());

  useEffect(() => {
    if (!started) return;
    const toCheck = grouped
      .map(([id]) => id)
      .filter((id) => {
        const known = status.get(id);
        return known !== 'live' && known !== 'missing';
      });
    if (toCheck.length === 0) return;
    let cancelled = false;
    void (async () => {
      const results = await Promise.all(
        toCheck.map(async (id): Promise<[string, BucketState]> => {
          const cached = Project.getByIdFromCache<Project>(id);
          if (cached) return [id, 'live'];
          const fetched = await Project.getById<Project>(id).catch(() => null);
          return [id, fetched ? 'live' : 'missing'];
        }),
      );
      if (cancelled) return;
      setStatus((previous) => {
        let changed = false;
        const next = new Map(previous);
        for (const [id, state] of results) {
          if (next.get(id) !== state) {
            next.set(id, state);
            changed = true;
          }
        }
        return changed ? next : previous;
      });
    })();
    return () => {
      cancelled = true;
    };
  }, [grouped, started, status]);

  // One close-all for every scope, project or Global. The set comes from the
  // SAME unfiltered snapshot the counts come from, keyed on the raw
  // `project_id` (no existence check), so a bucket whose project is missing
  // still owns its rows and can be cleared — the only way out for an orphan
  // the recover path cannot help. It is the SAME durable batch path the
  // strip's "Close all" uses: it waits for one backend acknowledgement before
  // hiding chips, because a close-all is usually followed by navigation that
  // would otherwise abort the fan-out and resurrect every tab.
  const closeScopeTabs = useCallback(
    async (projectId: string | null, beforeClose?: () => Promise<void>): Promise<void> => {
      const scopeTabs = tabsForProject(tabs, projectId);
      if (scopeTabs.length === 0) return;
      await closeFromUI(scopeTabs, beforeClose, projectId);
    },
    [tabs],
  );

  const buckets = useMemo<TabProjectBucket[]>(
    () =>
      grouped.map(([projectId, tabCount]) => {
        const cached = Project.getByIdFromCache<Project>(projectId) ?? null;
        const resolved = status.get(projectId);
        const state: BucketState = cached ? 'live' : resolved === 'missing' ? 'missing' : 'loading';
        const project = state === 'live' ? cached : null;
        const recover = async (): Promise<Project | null> => {
          if (project) return project;
          const computeNodeId = dataContext.computeNode?.id;
          if (!computeNodeId) return null;
          const recovered = await Project.recoverOrphaned(projectId, computeNodeId).catch(() => null);
          if (!recovered) return null;
          setStatus((previous) => {
            const next = new Map(previous);
            next.delete(projectId);
            next.set(recovered.id, 'live');
            return next;
          });
          return recovered;
        };
        return { projectId, project, state, tabCount, recover, closeAll: (beforeClose) => closeScopeTabs(projectId, beforeClose) };
      }),
    [grouped, status, closeScopeTabs],
  );

  const closeGlobal = useCallback<TabProjectBucket['closeAll']>((beforeClose) => closeScopeTabs(null, beforeClose), [closeScopeTabs]);

  return { buckets, globalTabCount, closeGlobal };
}

export function useSyncTranscriptTabName(
  tabHash: string | null | undefined,
  name: string | null | undefined,
): void {
  const tabs = useAllTabs();
  useEffect(() => {
    void tabManager.syncDockName(tabHash, name);
  }, [tabs, tabHash, name]);
}

export function useSyncContentTabNames(): void {
  useEffect(() => tabManager.attachContentEntitySync(), []);
}

import {
  EntityTypes,
  Tab,
  TabLifecycleState,
  perfTime,
  tabForDockKey,
  tabKey,
  tabManager,
  toplog,
  type NavigationCause,
} from '@sdk';
import { ViewMode } from '@src/contexts/view-mode-context';
import { isEmbeddedView } from '@src/tabs/embedded-tab';
import { goesHome } from '@src/tabs/guest-tab';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { DockPointer } from '@src/navigation/DockPointer';
import { isContentAssetDock } from '@src/navigation/content-asset-dock';
import { isAdoptableChildDock, isWorkspaceChildDock } from '@src/navigation/adoptable-child-dock';
import { ViewType } from '@src/types/ViewType';
import { currentNavigation, dockLabel, sinceTabSwitch } from '@src/navigation/tab-switch-state';

export interface TabSetupResult {
  tab: Tab | null;
  tabs?: readonly Tab[];
  error?: unknown;
}

export interface TabContentAdapter {
  /** `newTab`: this navigation created the tab. False for a closed tab it reopened. */
  setupTab(dock: DockPointer, newTab?: boolean): Promise<TabSetupResult>;
  cleanupTab(dock: DockPointer, tab: Tab): Promise<void>;
}

export interface SetupTabOptions {
  setupContent?: (newTab?: boolean) => Promise<void>;
  adapter?: TabContentAdapter;
  onMaterialized?: (tabs: readonly Tab[]) => void;
  /** Explicit workspace parent for a mounted-view adoption pass. */
  parentTabId?: string | null;
  /** Why it opens. Default: the navigation in flight. */
  cause?: NavigationCause;
}

const setupInFlight = new Map<string, Promise<TabSetupResult>>();

/** Tab hash → the id of the tab it goes right after (null: last), until the loader mints it. */
const openingAfter = new Map<string, string | null>();

export function placeNewTab(dock: DockPointer, afterTabId: string | null): void {
  if (dock.tabHash && !tabManager.findByDockKey(dock.tabHash)) openingAfter.set(dock.tabHash, afterTabId);
}

const defaultAdapter: TabContentAdapter = {
  setupTab: () => Promise.resolve({ tab: null }),
  cleanupTab: () => Promise.resolve(),
};

const adapters = new Map<string, TabContentAdapter>();

function isRedirectResponse(error: unknown): boolean {
  if (typeof Response !== 'undefined' && error instanceof Response) {
    return error.status >= 300 && error.status < 400 && error.headers.has('Location');
  }
  const candidate = error as { status?: number; headers?: { get?: (name: string) => string | null } } | null;
  return !!(
    candidate &&
    typeof candidate.status === 'number' &&
    candidate.status >= 300 &&
    candidate.status < 400 &&
    candidate.headers?.get?.('Location')
  );
}

function shouldMaterializeDock(dock: DockPointer): boolean {
  // Hub mode runs ephemeral: the hub backend has no `tab` entity, so never
  // materialize a persisted dock. Views render directly from the DockPointer.
  if (isHubOnly()) return false;
  if (!dock.tabHash) return false;
  // A framed view (forkit's terminal) runs a tab of its own page, never a saved one (embedded-tab.ts).
  if (isEmbeddedView(dock)) return false;
  if (dock.viewType === ViewType.AGENTIC_PROCESS) return false;
  return !(dock.viewType === ViewType.SHELL && dock.pointer === 'new_terminal');
}

async function materializeTab(
  dock: DockPointer,
  options: SetupTabOptions,
): Promise<{ tab: Tab | null; tabs: readonly Tab[]; newTab?: boolean }> {
  // Every awaited leg below is timed individually — measure per leg before
  // deciding what to cut. The reuse check reads the in-memory snapshot: the tab
  // being switched to is already in it, and a `list_all` here gated every URL
  // commit on a round trip. A false miss is safe — it falls through to
  // `ensureDock`, which reuses the row. Every path that writes re-reads through
  // `refresh()`, so this function is the one place the snapshot is adopted.
  const existing = await perfTime('materializeTab.snapshot(reuse-check)', () => tabManager.snapshotOrRefresh());
  const existingTab = tabForDockKey(existing, dock.tabHash);
  const cause = options.cause ?? currentNavigation().cause;
  const after = openingAfter.get(dock.tabHash ?? '');
  openingAfter.delete(dock.tabHash ?? '');
  // The URL says which workspace, if any, is hosting this dock. Only workspace
  // CONTENT may be adopted — content assets/files and a plain terminal (a shell
  // opened from inside the workspace belongs in its display, like a file). A
  // process/project/assets-list dock is a navigation *away* from the workspace,
  // and adopting those was how nested-workspace / process-under-process
  // corruption arose. This is the ONLY grouping seam; no navigation call site
  // knows about children, and the backend enforces the same invariant
  // (`_PARENT_FORBIDDEN_TARGET_TYPES` + `_pointer_is_adoptable_child`) as the
  // second belt. Resolving the host is a pure store read, which is what makes it
  // legal here at all: route loaders must stay fast.
  // `shown` is the URL saying the AGENT put this here (the workspace's active
  // display), which widens adoption to navigation surfaces: `flow show view events`
  // means "here is a screen for this session", not "leave". The flag existed for
  // exactly this and had no caller — the non-vibe listener passes an explicit
  // `parentTabId` instead — so a shown SCREEN arriving by navigation would have been
  // judged non-adoptable and silently dropped out of the workspace.
  // Anything opened inside a workspace is a tab of it, except an Assets list (one tab per scope).
  const addressesAdoptable = isAdoptableChildDock(dock) || isWorkspaceChildDock(dock);
  const hostTabId = tabManager.hostTab(dock)?.id ?? null;
  const parentTabId = addressesAdoptable ? (options.parentTabId ?? hostTabId) : null;
  // Mirror the backend's self-parent guard: a tab can never adopt itself, and
  // would otherwise re-resolve on every return navigation forever.
  const needsReparent =
    !!parentTabId && !!existingTab && existingTab.id !== parentTabId && existingTab.parent_tab_id !== parentTabId;

  // Re-parenting an already-resolved asset must not resolve/download that same
  // entity a second time. On a live editor the entity ref can be FETCHING for
  // viewer work, which made `getFromDockPointer` queue behind it and left the
  // Vibe transition half-open. The existing Tab already carries the exact
  // denormalized target/project metadata; send it through the same backend
  // `new_tab` ensure seam with only the new parent edge.
  if (needsReparent && existingTab?.pointer) {
    await perfTime('materializeTab.newTab(reparent)', () =>
      tabManager.newTab(existingTab.pointer, {
        targetType: existingTab.target_type,
        targetId: existingTab.target_id,
        projectId: existingTab.project_id,
        name: existingTab.name,
        iconKey: existingTab.icon_key,
        worktree: existingTab.worktree,
        parentTabId,
        pingCaller: false,
        cause,
      }),
    );
    await perfTime('materializeTab.refresh(reparent-adopt)', () => tabManager.refresh());
    const all = tabManager.getSnapshot();
    return { tab: tabForDockKey(all, dock.tabHash) ?? existingTab, tabs: all };
  }
  // Inverse of the adopt guard: a NON-adoptable dock must never CARRY a parent
  // either. A stale edge persisted onto e.g. an assets-list row (written under
  // the retired display-tab model, before the adoptable allow-list) resurrects
  // a vibe workspace around a top-level surface on every reuse — the rail's
  // project button re-opened the last process (RCA 2026-07-16). Falls through
  // to the mint below, where the backend (`ensure_tab`'s adoptable-pointer
  // guard) null-heals the row — same self-heal seam as its stale siblings.
  const staleParentEdge = !!existingTab?.parent_tab_id && !addressesAdoptable;
  // A lens dock can't trust the row's denormalized project_id: the loader
  // activates the TARGET entity's project on every load, and the indexer may
  // re-stamp that target through the disk→DB path (`sync_to_db`), which skips
  // the backend tab reconcile — so a reused snapshot goes stale and the strip
  // (which filters tabs by `project_id === activeProject`) hides the very tab
  // being shown ("no selected tab", RCA 2026-07-14). Re-check the row against
  // the SAME resolution `getFromDockPointer` persists (one cache-first target
  // GET, which also pre-warms the lens loader's own fetch): on agreement reuse
  // as usual; on drift fall through to the full mint, which re-derives and
  // self-heals the row.
  //
  // A web page is the same case from the other side: it has no target, so its
  // row belongs to the project it is opened in (`resolveDockTarget`), and a row
  // stamped elsewhere is likewise missing from the strip on screen. No target
  // means no fetch.
  //
  // Every content document is the same case again: its row's project is
  // `resolveTabProject` (the URL's presenting project, else the asset's own),
  // and an asset re-homed on disk drifts from a row stamped before. The target
  // read must be cache-first so a warm visit still asks the backend for nothing
  // (I4): `getByTypeId` is, the path lookup (`getEntityByPath`) is not — so only a
  // typeid-addressed document is re-checked here.
  const derivedProjectStale =
    (dock.viewType === ViewType.LENS ||
      dock.viewType === ViewType.WEB_APP ||
      (isContentAssetDock(dock) && !!dock.targetTypeId)) &&
    !!existingTab &&
    (await perfTime('materializeTab.resolveDockTarget(project)', () => tabManager.resolveDockTarget(dock)))
      .projectId !== (existingTab.project_id ?? null);
  // A session's sub tab stays the session's, and a dependency's app its consumer's, whatever the URL's scope.
  const takesHome =
    !!existingTab && !hostTabId && !dock.options?.consumerProject && goesHome(existingTab, dock.scopeProjectId);
  // Reuse an existing tab verbatim EXCEPT a project-less content tab (see the
  // project self-heal below), a tab whose derived project is stale or that goes home
  // (above), one that needs re-parenting into the active workspace, or one carrying a
  // stale parent edge. All of them fall through to `getFromDockPointer`, which re-derives
  // project_id from the asset and adopts (or sheds) the parent, self-healing
  // the row.
  //
  // The project self-heal is ASSET-scoped, not adoptable-scoped: a shell's
  // project_id is pinned at creation from the active project, never derived
  // from a target, and a project-less shell is a legitimate GLOBAL terminal.
  // Widening this to every adoptable dock would re-mint those on every single
  // navigation chasing a project_id that is correctly null.

  if (
    existingTab &&
    !derivedProjectStale &&
    !takesHome &&
    (existingTab.project_id || !isContentAssetDock(dock)) &&
    !needsReparent &&
    !staleParentEdge
  ) {
    return { tab: existingTab, tabs: existing };
  }

  toplog.log(['process_load', 'agentic_process.load'], `materializeTab cache-miss → new_tab round trip dock=${dock.tabHash}`);
  // Create-or-resolve the dock's tab. `getFromDockPointer` → `new_tab` returns
  // one PROJECT-SCOPED list (exactly that project, or Global), which must NEVER be
  // adopted into the manager's GLOBAL snapshot from the scoped response:
  // doing so erases every other project's tabs, collapsing the
  // footer projects-chip to a single project. Use the scoped list only to find
  // the materialized tab, then re-read the UNSCOPED global list for adoption.
  const { tabs: scoped, created } = await perfTime('materializeTab.ensureDock', () =>
    tabManager.ensureDock(takesHome ? dock.presentedInProject(existingTab.target_project_id) : dock, {
      parentTabId,
      // Unset, the backend places a new tab right after the one last on screen.
      afterTabId: after === null ? existing.at(-1)?.id : after,
      viewMode: dock.viewMode,
      pingCaller: false,
      cause,
    }),
  );
  const scopedTab = tabForDockKey(scoped, dock.tabHash);
  // A new top-level session changes no other row, so its tab need not wait for the full list.
  if (created && scopedTab && !parentTabId && scopedTab.target_type === EntityTypes.AgenticProcess) {
    return { tab: scopedTab, tabs: await tabManager.adoptCreated(scopedTab, scoped), newTab: created };
  }

  await perfTime('materializeTab.refresh(adopt)', () => tabManager.refresh());
  const all = tabManager.getSnapshot();
  return { tab: tabForDockKey(all, dock.tabHash) ?? scopedTab, tabs: all, newTab: created };
}

// Only a live first item can consume auto. A stale show must never reverse Exit.
export async function makeVibeTab(tab: Tab, cause?: NavigationCause): Promise<void> {
  if (tab.vibe_mode === 'on') return;
  if (tab.vibe_mode !== 'auto') throw new Error('Session has left Vibe');
  try {
    await tabManager.transition(tab, ViewMode.Vibe, 'auto', cause);
  } catch (error) {
    // Another window can have committed the very same first show.
    if (!tab.target_id || tabManager.sessionVibeMode(tab.target_id) !== 'on') throw error;
  }
}

function adapterFor(dock: DockPointer, options: SetupTabOptions): TabContentAdapter {
  if (options.setupContent) {
    const cleanupAdapter = options.adapter ?? defaultAdapter;
    return {
      async setupTab(_dock, newTab) {
        await options.setupContent?.(newTab);
        return { tab: null };
      },
      cleanupTab: (cleanupDock, tab) => cleanupAdapter.cleanupTab(cleanupDock, tab),
    };
  }
  return options.adapter ?? adapters.get(dock.viewType ?? '') ?? defaultAdapter;
}

export function registerTabContentAdapter(viewType: string, adapter: TabContentAdapter): void {
  adapters.set(viewType, adapter);
}

export function unregisterTabContentAdapter(viewType: string): void {
  adapters.delete(viewType);
}

export async function setupTab(dock: DockPointer, options: SetupTabOptions = {}): Promise<TabSetupResult> {
  const key = dock.tabHash;
  const adapter = adapterFor(dock, options);

  if (!key || !shouldMaterializeDock(dock)) {
    return adapter.setupTab(dock);
  }

  // A content asset that is already open can change presentation options
  // (notably Standard → Vibe) without re-listing/re-minting the same Tab.
  // The route loader still runs its content adapter — and therefore remains
  // the context writer — while the durable tab identity and recency stamp are
  // reused locally. Explicit parent adoption must pass through materializeTab.
  //
  // Deliberately the ASSET predicate, not the adoptable one: this skip exists
  // for the presentation morph on a live editor, where re-minting would queue
  // behind a FETCHING entity ref. A shell dock has no such morph, and routing
  // it through materializeTab on every navigation is exactly what re-asserts
  // its workspace adoption when it is reopened from inside the workspace.
  //
  // The skip rests on "same key ⇒ same content", which holds for every dock whose
  // key IS its content.
  //
  // Same for a HOST EDGE the row does not carry yet: a URL naming a host
  // (`?host=` — Discuss puts an open file under its chat) is a re-parent the
  // backend has to hear, and the cheap path never would. A pure store read.
  const opened = tabManager.lifecycle.get(key);
  const row = tabForDockKey(tabManager.getSnapshot(), key);
  const hostTabId = tabManager.hostTab(dock)?.id ?? null;
  const hostEdgeStale = !!hostTabId && !!row && row.id !== hostTabId && row.parent_tab_id !== hostTabId;
  if (
    isContentAssetDock(dock) &&
    !hostEdgeStale &&
    opened?.state === TabLifecycleState.Opened &&
    opened.tabId &&
    options.parentTabId === undefined
  ) {
    void tabManager.activate(opened.tabId).catch(() => {});
    try {
      await adapter.setupTab(dock);
      return { tab: null };
    } catch (error) {
      toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=tab_open_failed dock=${dockLabel(dock)} err:`, error);
      tabManager.lifecycle.set(key, TabLifecycleState.OpenFailed, {
        tabId: opened.tabId,
        error,
      });
      return { tab: null, error };
    }
  }

  // Materialization is keyed by tab identity, not presentation options. A
  // rapid Standard → Vibe transition can arrive while the initial asset tab is
  // still opening; sharing that work avoids two concurrent writes to the same
  // scoped tab. The host arrives with the URL, so the parent edge is settled by
  // this first materialization rather than by a later mounted-view pass.
  const inFlight = setupInFlight.get(key);
  if (inFlight) return inFlight;

  const alreadyOpened = opened?.state === TabLifecycleState.Opened;
  const promise = (async (): Promise<TabSetupResult> => {
    if (!alreadyOpened) tabManager.lifecycle.set(key, TabLifecycleState.Opening);
    let tab: Tab | null = null;
    let tabs: readonly Tab[] = [];
    try {
      const materialized = await materializeTab(dock, options);
      tab = materialized.tab;
      tabs = materialized.tabs;
      if (!tab) {
        // A gone target (deleted process or shell) mints no tab, and its content
        // loader owns the recovery redirect — so run it before failing the open.
        await adapter.setupTab(dock);
        throw new Error('Tab could not be materialized for this URL.');
      }
      if (!alreadyOpened) tabManager.lifecycle.set(key, TabLifecycleState.Opening, { tabId: tab.id });
      // Stamp recency on EVERY tab landing, not just terminals: `last_active_at`
      // is what scope-entry (project switching) reads as "the last tab open in
      // this project", so browse/content tabs (project, assets, plan, …) must
      // record selection too — the shell/process loaders' own stamp covers only
      // their tabs. Fire-and-forget: loaders stay fast.
      void tabManager.activate(tab.id).catch(() => {});
      options.onMaterialized?.(tabs);
      await adapter.setupTab(dock, materialized.newTab);
      if (!alreadyOpened || opened?.tabId !== tab.id) {
        tabManager.lifecycle.set(key, TabLifecycleState.Opened, { tabId: tab.id });
      }
      return { tab, tabs };
    } catch (error) {
      if (isRedirectResponse(error)) {
        throw error;
      }
      toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=tab_open_failed dock=${dockLabel(dock)} err:`, error);
      tabManager.lifecycle.set(key, TabLifecycleState.OpenFailed, { tabId: tab?.id ?? null, error });
      return { tab, tabs, error };
    }
  })();

  setupInFlight.set(key, promise);
  try {
    return await promise;
  } finally {
    setupInFlight.delete(key);
  }
}

export async function cleanupTab(
  dock: DockPointer,
  tab: Tab,
  options: { markClosing?: boolean } = {},
): Promise<void> {
  const key = tabKey(tab);
  if (options.markClosing !== false) {
    tabManager.lifecycle.set(key, TabLifecycleState.Closing, { tabId: tab.id });
  }
  try {
    await (adapters.get(dock.viewType ?? '') ?? defaultAdapter).cleanupTab(dock, tab);
  } catch (error) {
    toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=tab_close_failed dock=${dockLabel(dock)} err:`, error);
    tabManager.lifecycle.set(key, TabLifecycleState.CloseFailed, { tabId: tab.id, error });
    throw error;
  }
}

/**
 * Close a tab through its lifecycle: `Closing` is set synchronously (the strip
 * filters it out on the same tick), then adapter cleanup + backend close run.
 * Failure is fully conveyed through the `CloseFailed` lifecycle entry — the
 * promise never rejects (callers need no catch), resolving `[]` on failure.
 */
export async function closeTabWithLifecycle(tab: Tab): Promise<Tab[]> {
  const dockData = tab.dockPointer;
  const dock = dockData ? new DockPointer(dockData) : null;
  const key = tabKey(tab);
  try {
    if (dock) {
      await cleanupTab(dock, tab);
    } else {
      tabManager.lifecycle.set(key, TabLifecycleState.Closing, { tabId: tab.id });
    }
    return await tabManager.close(tab.id);
  } catch (error) {
    toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=tab_close_failed tab=${key} err:`, error);
    tabManager.lifecycle.set(key, TabLifecycleState.CloseFailed, { tabId: tab.id, error });
    return [];
  }
}

/**
 * Batch close waits for the one durable backend acknowledgement before hiding
 * the chips. This deliberately differs from the optimistic single-close path:
 * close-all completion is commonly followed immediately by reload/navigation,
 * which used to abort the fan-out requests and resurrect every tab.
 */
export async function closeTabsWithLifecycle(
  tabs: Tab[],
  projectId: string | null = null,
): Promise<Tab[]> {
  const unique = [...new Map(tabs.map((tab) => [tab.id, tab])).values()];
  const ready = (
    await Promise.all(
      unique.map(async (tab) => {
        const dockData = tab.dockPointer;
        const dock = dockData ? new DockPointer(dockData) : null;
        try {
          if (dock) await cleanupTab(dock, tab, { markClosing: false });
          return tab;
        } catch {
          return null;
        }
      }),
    )
  ).filter((tab): tab is Tab => tab !== null);

  if (ready.length === 0) return [];
  try {
    const result = await tabManager.closeMany(ready.map((tab) => tab.id), projectId);
    for (const tab of ready) {
      tabManager.lifecycle.set(tabKey(tab), TabLifecycleState.Closing, { tabId: tab.id });
    }
    return result;
  } catch (error) {
    toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=tab_close_failed tabs=${ready.length} err:`, error);
    for (const tab of ready) {
      tabManager.lifecycle.set(tabKey(tab), TabLifecycleState.CloseFailed, { tabId: tab.id, error });
    }
    return [];
  }
}

/** Materialize a dock. `materializeTab` adopts the global list itself, so
 *  this is `setupTab` under the name the loaders and their tests know. */
export async function setupTabAndAdopt(
  dock: DockPointer,
  options?: SetupTabOptions,
): Promise<void> {
  await setupTab(dock, options);
}

export function resetTabContentLifecycleForTests(): void {
  setupInFlight.clear();
  openingAfter.clear();
  adapters.clear();
  tabManager.lifecycle.resetForTests();
}

import { buildDetached } from '../APIEntity';
import type { IEntity } from '../IEntity';
import type { IDockPointer } from '../models/DockPointer';
import { TypeId } from '../models/TypeId';
import { EntityFactory } from '../schema/factory';
import { EntityTypes } from '../schema/types';
import { ViewType } from '../utils/ui/view-types';
import { Tab, type ConfirmedStops, type INewTabOpts, type ITab, type TabEnsureResult, type VibeMode } from '../entities/tab';
import { ConnectionManager, type BroadcastMessage, type DataOpType } from '../websocket';
import { TabLifecycleRegistry } from './tab-lifecycle-registry';
import { computeReorder } from './tab-order';
import { resolveNextTabPure } from './tab-selection';
import {
  tabForDockKey,
  tabForTargetId,
  tabOwnsTarget,
  tabsForProject,
  terminalTabsForScope,
  type TabScope,
} from './tab-selectors';

type TabConnection = Pick<ConnectionManager, 'on' | 'off'>;

/** The low-level wire operations used by TabManager. The production gateway is
 * `Tab`; the seam exists so a manager can be tested without replacing global
 * SDK state. */
export interface TabGateway {
  listAll(): Promise<Tab[]>;
  history(limit: number): Promise<Tab[]>;
  newTab(pointer: string, options?: INewTabOpts): Promise<Tab[]>;
  getFromDockPointer(
    dock: IDockPointer,
    options?: { parentTabId?: string | null; afterTabId?: string | null; pingCaller?: boolean; viewMode?: string | null },
  ): Promise<TabEnsureResult>;
  resolveDockTarget(dock: IDockPointer): ReturnType<typeof Tab.resolveDockTarget>;
  activateById(tabId: string): Promise<void>;
  closeById(tabId: string, confirmed?: ConfirmedStops): Promise<Tab[]>;
  closeManyByIds(tabIds: string[], projectId?: string | null, confirmed?: ConfirmedStops): Promise<Tab[]>;
  renameById(tabId: string, name: string): Promise<Tab[]>;
  setNameById(tabId: string, name: string, options?: { pingCaller?: boolean }): Promise<Tab[]>;
  reorder(
    tabId: string,
    afterId: string | null,
    beforeId: string | null,
    projectId?: string | null,
  ): Promise<Tab[]>;
  moveOutById(tabId: string, afterId: string | null, beforeId: string | null): Promise<string | null>;
}

export interface TabManagerOptions {
  gateway?: TabGateway;
  connection?: TabConnection | (() => TabConnection);
}

const defaultConnection = (): TabConnection => ConnectionManager.getInstance();

function coerceTab(tab: Tab | ITab): Tab {
  if (tab instanceof Tab) return tab;
  try {
    return new Tab(tab);
  } catch {
    // Constructing a second entity with an already-cached id can throw. Keep
    // the old store's data-only fallback so adopting a wire list stays total.
    const fallback = Object.create(Tab.prototype) as Tab;
    Object.assign(
      fallback,
      {
        id: tab.id ?? '',
        type: Tab.type,
        pointer: '',
        target_type: null,
        target_id: null,
        parent_tab_id: null,
        visible: true,
        icon_key: null,
        worktree: false,
        name: null,
        project_id: null,
        tab_order: 0,
        last_active_at: null,
        status: null,
        is_disabled: false,
      },
      tab,
    );
    return fallback;
  }
}

/**
 * Headless owner of the canonical, unscoped tab projection and tab-domain
 * operations. It deliberately owns no selected-tab state and performs no
 * navigation: selection remains URL-first in the application.
 */
export class TabManager {
  readonly lifecycle = new TabLifecycleRegistry();

  private readonly gateway: TabGateway;
  private readonly getConnection: () => TabConnection;
  private snapshot: Tab[] = [];
  private readonly listeners = new Set<() => void>();
  private refreshInFlight: Promise<Tab[]> | null = null;
  private refreshRequestedAgain = false;
  private attached = false;
  /** The initial load has been STARTED (it may still be in flight). */
  private loadedOnce = false;
  /** A list has been ADOPTED: the snapshot can answer navigation decisions. */
  private hydrated = false;
  private broadcastHandler: ((message: BroadcastMessage) => void) | null = null;
  private attachedConnection: TabConnection | null = null;
  private pendingIntentKey: string | null = null;

  constructor(options: TabManagerOptions = {}) {
    this.gateway = options.gateway ?? Tab;
    const connection = options.connection;
    this.getConnection =
      typeof connection === 'function'
        ? connection
        : connection
          ? () => connection
          : defaultConnection;
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getSnapshot = (): readonly Tab[] => this.snapshot;

  private notify(): void {
    for (const listener of this.listeners) listener();
  }

  private refreshInBackground(): void {
    // Explicit refresh callers receive failures. Event/startup refreshes own
    // them so a disconnected backend cannot create an unhandled rejection.
    void this.refresh().catch(() => undefined);
  }

  attachTabsChangedPing(): void {
    if (this.attached) return;
    const connection = this.getConnection();
    const handler = (message: BroadcastMessage): void => {
      if (message?.broadcast_type === 'tabs_changed') this.refreshInBackground();
    };
    connection.on('on_broadcast', handler);
    this.attached = true;
    this.attachedConnection = connection;
    this.broadcastHandler = handler;
  }

  ensureInitialLoad(): void {
    if (this.loadedOnce || this.hydrated) {
      this.loadedOnce = true;
      return;
    }
    this.loadedOnce = true;
    this.refreshInBackground();
  }

  start(): void {
    this.attachTabsChangedPing();
    this.ensureInitialLoad();
  }

  refresh(): Promise<Tab[]> {
    if (this.refreshInFlight) {
      this.refreshRequestedAgain = true;
      return this.refreshInFlight;
    }

    this.refreshInFlight = (async () => {
      try {
        let tabs = await this.gateway.listAll();
        this.adoptGlobal(tabs);
        while (this.refreshRequestedAgain) {
          this.refreshRequestedAgain = false;
          tabs = await this.gateway.listAll();
          this.adoptGlobal(tabs);
        }
        return tabs;
      } finally {
        this.refreshInFlight = null;
        this.refreshRequestedAgain = false;
      }
    })();
    return this.refreshInFlight;
  }

  /** Replace the canonical store with an unscoped `list_all` projection. */
  adoptGlobal(tabs: readonly (Tab | ITab)[]): void {
    this.snapshot = tabs.map(coerceTab);
    this.hydrated = true;
    // Lifecycle observers must settle before tab observers render this list.
    this.lifecycle.reconcile(this.snapshot);
    this.notify();
  }

  /**
   * Show a tab this window just created without waiting for the full list, which is re-read behind it.
   * `strip` is its project's tabs as the server answered: the new row goes after its neighbour there, and
   * nothing else of that scoped list is adopted. A read already running may predate the row and would
   * take it away again, so that one is waited for.
   */
  async adoptCreated(tab: Tab, strip: readonly Tab[]): Promise<readonly Tab[]> {
    if (this.refreshInFlight) {
      await this.refresh();
      return this.snapshot;
    }
    const before = strip[strip.findIndex((row) => row.id === tab.id) - 1];
    const others = this.snapshot.filter((row) => row.id !== tab.id);
    const at = others.findIndex((row) => row.id === before?.id) + 1 || others.length;
    this.adoptGlobal([...others.slice(0, at), tab, ...others.slice(at)]);
    this.refreshInBackground();
    return this.snapshot;
  }

  previewReorder(reorderId: string, afterId: string | null, beforeId: string | null): void {
    const byId = new Map(this.snapshot.map((tab) => [tab.id, tab]));
    const order = computeReorder(
      this.snapshot.map((tab) => tab.id),
      reorderId,
      afterId,
      beforeId,
    );
    // Asked on every pointer move of a drag; only a new order is worth a render.
    if (order.every((id, i) => this.snapshot[i]?.id === id)) return;
    this.snapshot = order.map((id) => byId.get(id)).filter((tab): tab is Tab => tab != null);
    this.notify();
  }



  forProject(projectId: string | null): Tab[] {
    return tabsForProject(this.snapshot, projectId);
  }




  /** A session's open tab — its terminal, chat and Vibe presentations are one row — or null. */
  sessionTab(processId: string): Tab | null {
    return this.snapshot.find((t) => t.visible && tabOwnsTarget(t, processId, EntityTypes.AgenticProcess)) ?? null;
  }

  /** The Vibe mode of a session's open tab (`Tab.vibe_mode`), or null when it has none. */
  sessionVibeMode(processId: string): VibeMode | null {
    return this.sessionTab(processId)?.vibe_mode ?? null;
  }

  findByDockKey(key: string | null | undefined): Tab | null {
    return tabForDockKey(this.snapshot, key);
  }

  setPendingIntent(key: string | null): void {
    this.pendingIntentKey = key;
  }

  peekPendingIntent(): string | null {
    return this.pendingIntentKey;
  }

  consumePendingIntent(): void {
    this.pendingIntentKey = null;
  }

  resolveNext(
    tabs: readonly Tab[],
    excludeIds?: ReadonlySet<string>,
    preferProjectId?: string | null,
  ): Tab | null {
    const result = resolveNextTabPure({
      tabs,
      excludeIds,
      preferProjectId,
      pendingIntentKey: this.pendingIntentKey,
    });
    if (result.consumedPendingIntent) this.consumePendingIntent();
    return result.tab;
  }

  listAll(): Promise<Tab[]> {
    return this.gateway.listAll();
  }

  /** The top-level tabs last used, newest first, open and closed alike. Not the strip's list. */
  history(limit: number): Promise<Tab[]> {
    return this.gateway.history(limit);
  }

  /** A list has been adopted — an empty snapshot now means "no tabs", not "not loaded yet". */
  isHydrated(): boolean {
    return this.hydrated;
  }

  /**
   * The global tab list for a navigation decision: the in-memory snapshot once
   * it has been adopted at least once, a `list_all` round trip only before that.
   *
   * The snapshot is kept current by every write that returns a list and by the
   * `tabs_changed` broadcast, so re-listing on every click bought nothing but a
   * round trip on the switch path — the one place a switch is felt.
   */
  async snapshotOrRefresh(): Promise<readonly Tab[]> {
    return this.hydrated ? this.snapshot : this.refresh();
  }

  newTab(pointer: string, options?: INewTabOpts): Promise<Tab[]> {
    return this.gateway.newTab(pointer, options);
  }

  /** An open passes a mode only to initialize a new tab. */
  async ensureDock(
    dock: IDockPointer,
    options: {
      parentTabId?: string | null;
      afterTabId?: string | null;
      viewMode?: string | null;
      pingCaller?: boolean;
    } = {},
  ): Promise<TabEnsureResult> {
    return this.gateway.getFromDockPointer(dock, options);
  }

  /** One pending change per session. Repeated clicks or concurrent first shows share the same result. */
  private readonly transitions = new Map<string, { mode: string; result: Promise<void> }>();

  isTransitioning(id: string): boolean {
    return this.transitions.has(id);
  }

  transition(tab: Tab, mode: string, intent: 'auto' | 'switch'): Promise<void> {
    const id = tab.id;
    const pending = this.transitions.get(id);
    if (pending) {
      if (pending.mode === mode) return pending.result;
      return Promise.reject(new Error('A session switch is already in progress'));
    }
    const commit = async () => {
      // A refresh mutates cached rows in place. Capture the precondition before sending.
      const revision = tab.workspace_revision;
      let failure: unknown;
      try {
        await Tab.transition(id, mode, intent, revision);
      } catch (error) {
        failure = error;
      }
      // A lost reply can still mean the change committed. Follow the saved layout without replaying it.
      const saved = (await this.refresh()).find((row) => row.id === id);
      if (saved?.session_mode !== mode || saved.workspace_revision <= revision) {
        if (failure instanceof Error) throw failure;
        throw new Error('Session changed in another window');
      }
    };
    const result = commit().finally(() => this.transitions.delete(id));
    this.transitions.set(id, { mode, result });
    return result;
  }

  /** The open session tab `dock` is a sub tab of (`<hash>|@<session>`), or null. */
  hostTab(dock: IDockPointer): Tab | null {
    const host = dock.tabHash?.split('|@')[1];
    return host ? this.findByDockKey(`${ViewType.SHELL}|${host}`) : null;
  }

  /** That session's project: a sub tab belongs there, whatever project owns its content. */
  hostProject(dock: IDockPointer): string | null {
    return this.hostTab(dock)?.project_id ?? null;
  }

  async resolveDockTarget(dock: IDockPointer): ReturnType<typeof Tab.resolveDockTarget> {
    const resolved = await this.gateway.resolveDockTarget(dock);
    return { ...resolved, projectId: this.hostProject(dock) ?? resolved.projectId };
  }

  activate(tabId: string): Promise<void> {
    this.stampRecencyLocally(tabId);
    // One navigation activates its tab twice (the warm open and the loader's recency stamp):
    // a second activate of a tab already being activated joins that request.
    const open = this.activating.get(tabId);
    if (open) return open;
    const request = this.gateway.activateById(tabId).finally(() => {
      if (this.activating.get(tabId) === request) this.activating.delete(tabId);
    });
    this.activating.set(tabId, request);
    return request;
  }

  private readonly activating = new Map<string, Promise<void>>();

  /**
   * `activate` broadcasts no `tabs_changed`, so the snapshot would keep the old
   * stamp — and recency is what project entry resolves against (read on demand
   * via `resolveNext`). No `notify()`: that would re-render every tab
   * subscriber on every switch; the server's next list carries the same stamp.
   */
  private stampRecencyLocally(tabId: string): void {
    const tab = this.snapshot.find((t) => t.id === tabId);
    if (tab) tab.last_active_at = Date.now();
  }

  close(tabId: string, confirmed?: ConfirmedStops): Promise<Tab[]> {
    return confirmed ? this.gateway.closeById(tabId, confirmed) : this.gateway.closeById(tabId);
  }

  closeMany(tabIds: string[], projectId?: string | null, confirmed?: ConfirmedStops): Promise<Tab[]> {
    return confirmed
      ? this.gateway.closeManyByIds(tabIds, projectId, confirmed)
      : this.gateway.closeManyByIds(tabIds, projectId);
  }

  rename(tabId: string, name: string): Promise<Tab[]> {
    return this.gateway.renameById(tabId, name);
  }

  setName(tabId: string, name: string, options?: { pingCaller?: boolean }): Promise<Tab[]> {
    return this.gateway.setNameById(tabId, name, options);
  }

  reorder(
    tabId: string,
    afterId: string | null,
    beforeId: string | null,
    projectId?: string | null,
  ): Promise<Tab[]> {
    return this.gateway.reorder(tabId, afterId, beforeId, projectId);
  }

  /** Move a workspace's nested tab to the top level, into the drop-gap; the top-level tab. */
  async moveOut(tabId: string, afterId: string | null, beforeId: string | null): Promise<Tab | null> {
    const movedId = await this.gateway.moveOutById(tabId, afterId, beforeId);
    const tabs = await this.refresh();
    return tabs.find((tab) => tab.id === movedId) ?? null;
  }

  async getTerminalTabsSnapshot(scope: TabScope = 'all', projectId: string | null = null): Promise<Tab[]> {
    // The loaded list, like every switch-path read (`snapshotOrRefresh`): writes
    // and the `tabs_changed` broadcast keep it current, so re-listing here only
    // made the default-shell / fallback routes wait on a round trip every visit.
    const tabs = await this.snapshotOrRefresh();
    return terminalTabsForScope(tabs, scope, projectId);
  }

  async closeTarget(target: TypeId | string): Promise<void> {
    const tab = await this.resolveTargetFromStore(target);
    if (tab) await this.close(tab.id);
  }

  async renameTarget(target: TypeId | string, name: string): Promise<void> {
    const tab = await this.resolveTargetFromStore(target);
    if (tab) await this.rename(tab.id, name);
  }

  async syncTargetName(target: TypeId | string, name: string): Promise<void> {
    const tab = await this.resolveTargetFromStore(target);
    if (tab && tab.name !== name) await this.setName(tab.id, name);
  }

  async syncDockName(tabHash: string | null | undefined, name: string | null | undefined): Promise<void> {
    const trimmed = name?.trim();
    if (!tabHash || !trimmed) return;
    const tab = this.findByDockKey(tabHash);
    if (!tab || tab.name === trimmed) return;
    await this.setName(tab.id, trimmed, { pingCaller: false });
    await this.refresh();
  }

  attachContentEntitySync(): () => void {
    const connection = this.getConnection();
    const handler = (_typeIdString: string, op: DataOpType, data: IEntity): void => {
      if (op === 'delete') return;
      const type = (data as { type?: string | null } | null)?.type;
      if (type === EntityTypes.Shell || type === EntityTypes.AgenticProcess) return;
      const id = data?.id;
      const remote = (data as { remote?: unknown } | null)?.remote;
      if (!type || !id) return;
      const tab = this.snapshot.find((candidate) => tabOwnsTarget(candidate, id, type));
      if (!tab) return;
      // As a tab is named when it opens (`getTabName`): a conversation, an app or an agent by its title.
      const entity = EntityFactory.getEntityConstructor(type) ? buildDetached(() => EntityFactory.createEntity(data)) : null;
      const said = entity && !entity.hasSyntheticDisplayName ? entity.displayName : null;
      const name = said ?? (data as { name?: string | null }).name;
      const nameChanged = typeof name === 'string' && name.length > 0 && tab.name !== name;
      const remoteChanged = typeof remote === 'boolean' && tab.target_remote !== remote;
      if (!nameChanged && !remoteChanged) return;
      void (async () => {
        if (nameChanged) await this.setName(tab.id, name, { pingCaller: false });
        await this.refresh();
      })().catch(() => undefined);
    };
    connection.on('on_data_op', handler);
    return () => connection.off('on_data_op', handler);
  }

  stampTargetRecency(targetType: string, targetId: string): void {
    const matches = (tab: Tab): boolean => tabOwnsTarget(tab, targetId, targetType);
    const cachedId = this.snapshot.find(matches)?.id;
    const resolvedId =
      cachedId !== undefined
        ? Promise.resolve(cachedId)
        : this.refresh().then((tabs) => tabs.find(matches)?.id);
    void resolvedId
      .then((id) => (id ? this.activate(id) : undefined))
      .catch(() => undefined);
  }

  resetForTests(): void {
    if (this.attachedConnection && this.broadcastHandler) {
      this.attachedConnection.off('on_broadcast', this.broadcastHandler);
    }
    this.snapshot = [];
    this.listeners.clear();
    this.refreshInFlight = null;
    this.refreshRequestedAgain = false;
    this.attached = false;
    this.loadedOnce = false;
    this.hydrated = false;
    this.broadcastHandler = null;
    this.attachedConnection = null;
    this.pendingIntentKey = null;
    this.transitions.clear();
    this.lifecycle.resetForTests();
  }

  private parseTarget(target: TypeId | string): string | null {
    try {
      return new TypeId(typeof target === 'string' ? target : target.toString()).id;
    } catch {
      return null;
    }
  }

  private async resolveTargetFromStore(target: TypeId | string): Promise<Tab | null> {
    const targetId = this.parseTarget(target);
    if (!targetId) return null;
    let tabs = this.snapshot;
    if (tabs.length === 0) tabs = await this.refresh();
    return tabForTargetId(tabs, targetId);
  }
}

export const tabManager = new TabManager();

import type { ShowPlacement, ShowTarget } from '@sdk';
import { AgenticProcess, dataManager, fsStore, tabManager, TypeId, type IEntity } from '@sdk';
import { useEntityOps } from '@sdk/react/hooks';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { sessionIdForDock } from '@src/contexts/view-mode-context';
import { useDockNavigation } from '@src/navigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { dockForDisplayTarget } from '@src/navigation/display-target-pointer';
import { activeDisplayDock, openActiveDisplay, opensOutsideWorkspace } from '@src/navigation/open-active-display';
import { presentDockTab } from '@src/navigation/present-dock-tab';
import { ViewType } from '@src/types/ViewType';
import { makeVibeTab } from '@src/tabs/tab-content-lifecycle';

import { useCallback, useEffect, useRef } from 'react';

/**
 * `flow show` from a process NOT open as a host tab — mint the target as a tab
 * beside the calling process.
 *
 * The verb is one address; the PRESENTATION adapts, and the backend decides it
 * (`placement`, from `tab.show_placement`): a process open as a HOST (Vibe) tab
 * pins the target in its own Display pane (`vibe-workspace` /
 * `asset-vibe-workspace`), so this listener leaves it alone — except a SCREEN,
 * which nests as that tab's child. Any other process has no display pane, so the
 * target becomes what it would have been if the user had opened it: a top-level
 * tab, placed immediately after the process's own tab. A tab still on Vibe `auto`
 * (`placement.enter`) becomes a Vibe tab instead, with the target inside it
 * (`enterVibeForShow`) — the one show that changes how its session is presented. Two sessions shown two
 * ways each get their own answer — it is no longer one app-wide mode.
 *
 * **It never navigates.** A show is the agent saying "this is ready", not "drop
 * what you are doing" — and unlike vibe's pane repaint, navigating here would
 * yank a user who is mid-task in another tab. The intent is carried instead by
 * a brief glow on the destination tab and the Shown chip on the process's
 * bottom ribbon (beside Open Plan). Three problems
 * fall away with the navigation: a background agent cannot interrupt anyone,
 * `on_show`'s broadcast to EVERY client (browser tabs, `/win` popouts, the
 * desktop shell) becomes idempotent — minting one deterministic row N times is
 * still one row and zero navigations — and there is no race with a route loader.
 */
/** Stable identity — `useEntityOps` re-subscribes when this changes. */
const PROCESS_TYPES = [AgenticProcess.type];

/**
 * Is this persisted show NEWS to a client that mounted at `mountedAt`?
 *
 * A tab is durable, so a show stamped before we mounted is already represented
 * — its tab exists, or the user closed it deliberately — and acting on it would
 * undo that close on every reload. Only a show newer than the mount is news.
 *
 * Pure and exported for the regression test: the first version of this gate
 * used a "first observation sets a baseline" flag, which is correct for the
 * per-process vibe surfaces but WRONG here, because this listener serves every
 * process — whichever unrelated process updated first consumed the baseline and
 * every stale target sailed through. Verified in the browser: a closed tab came
 * back on reload.
 */
export function isFreshShow(
  displayStack: ReadonlyArray<{ shown_at?: string }> | undefined,
  mountedAt: number,
): boolean {
  const newestAt = Date.parse(displayStack?.[displayStack.length - 1]?.shown_at ?? '');
  return Number.isFinite(newestAt) && newestAt >= mountedAt;
}

/** No placement (an older backend): no anchor, not a host — a plain tab at the end. */
const NO_PLACEMENT: ShowPlacement = { tab_id: null, host: false, project_id: null };

/**
 * Where this listener puts a show, from the backend's placement — or null when
 * it is not this listener's to place (a host tab's own Display pane pins it).
 * Another session or a project is a tab beside, whatever the placement.
 * Pure and exported for the test.
 */
export function showTabSlot(
  target: ShowTarget,
  placement: ShowPlacement,
): { afterTabId: string | null; parentTabId: string | null } | null {
  if (showsWorkspace(target)) return { afterTabId: placement.tab_id, parentTabId: null };
  const screen = target.kind === 'dock';
  if (placement.host && !screen) return null;
  return { afterTabId: placement.tab_id, parentTabId: placement.host && screen ? placement.tab_id : null };
}

/** The target is another session or a project: it has a workspace of its own. */
function showsWorkspace(target: ShowTarget): boolean {
  const dock = dockForDisplayTarget(target);
  return !!dock && opensOutsideWorkspace(dock);
}

/**
 * The first show of a session whose tab is on Vibe `auto`: the tab becomes a Vibe tab with
 * the target inside it: the row is re-pointed and the target minted as its child, and the
 * backend records `on`. On screen the page also moves to the target's place in the workspace;
 * anywhere else nobody's screen moves. The session's later shows come here too (`handle`):
 * the row is already a Vibe tab, but its workspace may not be mounted to take them yet.
 */
async function enterVibeForShow(
  processId: string,
  target: ShowTarget,
  placement: ShowPlacement,
  nav: { navigation: ReturnType<typeof useDockNavigation>['navigation']; currentDock: DockPointer | null },
): Promise<void> {
  const host = new TypeId(AgenticProcess.type, processId).toString();
  if (plainSessionOnScreen(nav.currentDock, processId)) {
    const shown = openActiveDisplay({ target, ...nav, host, projectId: placement.project_id, push: true });
    if (!shown) void nav.navigation.enterVibe({ processId });
  }
  // Minted here as well, on screen or not: with shows in quick succession a navigation is
  // replaced by the next before its loader runs, and the item it named would get no tab.
  const sessionTab = tabManager.sessionTab(processId);
  if (sessionTab) makeVibeTab(sessionTab);
  const child = activeDisplayDock(target, { host, projectId: placement.project_id });
  if (child) await presentDockTab(child, { projectId: placement.project_id, parentTabId: placement.tab_id });
}

/** This client still shows `processId` as a plain session tab — no Vibe workspace is mounted for it. */
function plainSessionOnScreen(dock: DockPointer | null, processId: string): boolean {
  return !!dock && dock.viewType !== ViewType.VIBE && sessionIdForDock(dock) === processId;
}

export function useShowTargetListener(): void {
  const { navigation, currentDock } = useDockNavigation();
  // Read at event time: the listener subscribes once, the page on screen changes under it.
  const navRef = useRef({ navigation, currentDock });
  navRef.current = { navigation, currentDock };
  /** Sessions this client took into Vibe on a show (see `handle`). */
  const enteredRef = useRef(new Set<string>());

  // The first live event confirms the durable update. Later live events are
  // new shows, even when their target is identical, and must replay the cue.
  const handledRef = useRef(new Map<string, { key: string; sawLive: boolean }>());
  // Persisted shows older than this are history, not commands (see below).
  const mountedAtRef = useRef(Date.now());

  const showTarget = useCallback(
    async (
      processId: string,
      target: ShowTarget,
      placement: ShowPlacement,
      slot: { afterTabId: string | null; parentTabId: string | null },
    ): Promise<void> => {
      const found = dockForDisplayTarget(target);
      // A screen nested in a workspace is a tab OF that workspace (keyed `|@<host>`), never the
      // same screen's top-level tab pulled in.
      const dock = found && slot.parentTabId ? found.withHost(`${AgenticProcess.type}-${processId}`) : found;
      if (!dock) {
        // A real answer, not a failure: an entity type with no editor and no
        // path, or an `app` with no dev server, addresses nothing openable. The
        // target still lives in the process's display history.
        console.debug('[flow show] target has no dock in this mode', target);
        return;
      }

      // The project is the showing process's, decided by the backend with the rest
      // of the placement — never read off this client's tab snapshot.
      await presentDockTab(dock, { projectId: placement.project_id, ...slot });
    },
    [],
  );

  const handle = useCallback(
    (processId: string, target: ShowTarget | null | undefined, placement: ShowPlacement, live = false): void => {
      if (!target || !processId) return;
      // The host gate lives HERE, not on the subscriptions, because it depends
      // on the target's KIND. A host tab pins a deliverable (file / entity /
      // webapp) in its Display pane, so this listener leaves those alone — but a
      // SCREEN has no place in that pane, so it is minted as the host's child.
      // A process not open as a host has no pane at all and mints every kind.
      // A session this client took into Vibe keeps getting its shows placed here: its workspace
      // takes them over only once it is mounted and listening, and a show in between has nobody.
      // Placing one twice is the same row.
      const entering =
        !showsWorkspace(target) &&
        (!!placement.enter ||
          (placement.host &&
            (enteredRef.current.has(processId) || plainSessionOnScreen(navRef.current.currentDock, processId))));
      // Entering Vibe is for the show as it happens: the stored placement is a fact about THEN,
      // and replayed after the user left Vibe it would take the tab back in.
      if (entering && !live) return;
      const slot = showTabSlot(target, placement);
      if (!slot && !entering) return;
      // A live show means "ready", and a rewrite on disk fires no FS event: bump the file's
      // revision so an open viewer (the HTML preview keys its frame on it) reloads.
      if (live && target.path && !target.is_dir)
        fsStore.getState().invalidate(LOCAL_COMPUTE_NODE, target.path, 'content');
      const key = JSON.stringify(target);
      const previous = handledRef.current.get(processId);
      if (previous?.key === key) {
        if (!live) return;
        if (!previous.sawLive) {
          previous.sawLive = true;
          return;
        }
      }
      handledRef.current.set(processId, { key, sawLive: live });
      if (entering) {
        enteredRef.current.add(processId);
        void enterVibeForShow(processId, target, placement, navRef.current);
      } else if (slot) void showTarget(processId, target, placement, slot);
    },
    [showTarget],
  );

  // Live channel — the transient `on_show` entity event. Manager-level rather
  // than bound to one process instance: outside vibe there is no "session", and
  // since nothing steals focus it is safe to serve every process at once.
  useEffect(() => {
    // No mode gate here — `handle` decides per target (see `mintsTab`).
    // The `dataManager` SINGLETON is the emitter (`FlowSync/store.ts` surfaces
    // every entity event at manager level). Note `dataContext.dataManager` is
    // NOT it — that property does not exist, so reading the manager from the
    // context yields undefined and silently kills the subscription.
    const onEntityEvent = (typeId: TypeId, event: string, payload: Record<string, unknown>): void => {
      if (event !== 'on_show' || typeId.type !== AgenticProcess.type) return;
      // The live event is the target plus the backend's `placement`; split them,
      // so the dedupe key matches the durable copy (a bare `last_shown`).
      const { placement, ...target } = payload as ShowTarget & { placement?: ShowPlacement };
      handle(typeId.id, target, placement ?? NO_PLACEMENT, true);
    };
    dataManager.on('on_entity_event', onEntityEvent);
    return () => {
      dataManager.off('on_entity_event', onEntityEvent);
    };
  }, [handle]);

  // Durable channel — `on_show` persists `context_data.last_shown` BEFORE it
  // emits the transient event, so any process update carries the newest target
  // and covers a client that attached while a show was in flight.
  //
  // The timestamp gate is what stops it from resurrecting the dead: a tab is
  // durable, so a show that predates this client is ALREADY represented (its
  // tab exists, or the user closed it on purpose) and re-minting it would undo
  // that close on every reload. Only a show stamped after we mounted is news.
  //
  // Compared per event, deliberately NOT via a "first observation establishes a
  // baseline" flag: this listener serves EVERY process, so a single flag gets
  // consumed by whichever unrelated process updates first and then waves every
  // stale target through. (The per-process vibe surfaces can use that shape
  // because each instance watches exactly one process; this one cannot.)
  const onProcessOp = useCallback(
    (typeId: TypeId, op: 'create' | 'update' | 'delete', data: IEntity | undefined): void => {
      // A `delete` frame has no payload at all, so there is nothing to read and
      // nothing a deletion could ever be showing. Returning early here is not
      // defensive noise: dereferencing the absent payload threw a TypeError that
      // aborted the bus's `forEach`, so the delete never reached the entity cache,
      // the tab manager, or any other listener registered after this one.
      if (op === 'delete' || !data) return;
      const context = (
        data as IEntity & {
          context_data?: {
            last_shown?: ShowTarget;
            show_placement?: ShowPlacement;
            display_stack?: Array<{ shown_at?: string }>;
          };
        }
      ).context_data;
      const shown = context?.last_shown;
      if (!shown) return;
      if (!isFreshShow(context?.display_stack, mountedAtRef.current)) return;
      handle(typeId.id, shown, context?.show_placement ?? NO_PLACEMENT);
    },
    [handle],
  );
  useEntityOps(PROCESS_TYPES, onProcessOp);
}

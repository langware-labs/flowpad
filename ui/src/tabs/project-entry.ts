import type { CauseHint } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { allScope, projectScope } from '@src/lib/scope-filter';
import { tabHostFor } from '@src/navigation/tab-hosts';
import { VIEWER_REGISTRY, ViewType } from '@src/types/ViewType';
import {
  AgenticProcess,
  childrenOfTab,
  ContextEntitiesEnum,
  dataContext,
  resolveNextTabPure,
  tabHasRecency,
  tabInProject,
  tabManager,
  tabOwnerProject,
  topLevelTabsForProject,
  type Tab,
} from '@sdk';

/** Whether a view keeps one tab per scope (Assets, Explorer, Desktop) — the
 *  browse surfaces that translate across projects by swapping the scope. */
function isScopeKeyedView(viewType: string | null | undefined): viewType is ViewType {
  return !!viewType && !!VIEWER_REGISTRY[viewType as ViewType]?.scopeKeyed;
}

/**
 * Whether resuming `tab` would leave the project being entered: a chat of another
 * project, presented in this strip. The shell loader redirects it to the chat's own
 * project. Read off the chat — the tab list reports no `target_project_id` for sessions.
 */
async function resumesElsewhere(tab: Tab, projectId: string | null): Promise<boolean> {
  const dock = tab.dockPointer;
  // Inside a Vibe tab the chat resumes nested in its host, which keeps the project.
  if (!dock?.presentedIn || tab.parent_tab_id || tab.target_type !== AgenticProcess.type || !tab.target_id)
    return false;
  const process =
    AgenticProcess.getByIdFromCache<AgenticProcess>(tab.target_id) ??
    (await AgenticProcess.getById<AgenticProcess>(tab.target_id).catch(() => null));
  return !!process && (await tabOwnerProject(dock, process)) !== projectId;
}

/**
 * The dock to navigate to when ENTERING a scope — a project (`projectId`) or the
 * Global scope (`projectId === null`). The single "switch scope" resolver shared
 * by every switcher (the nav bar's `RuntimeChip` project list, the footer
 * `OpenProjectComponent` modal).
 *
 * Resolution order:
 *   1. The scope's KNOWN last-active tab — only tabs that carry a
 *      `last_active_at` stamp count (every tab landing stamps it, see
 *      `setupTab`). No recency stamp anywhere means "we don't know", never
 *      "guess by strip order". A tab that would leave the scope is skipped
 *      ({@link resumesElsewhere}).
 *   2. No known tab: when the CURRENT view is scope-keyed (Assets/Explorer/
 *      Desktop), stay on that view re-scoped to the destination — switching
 *      projects from a browse surface keeps you on that surface.
 *   3. Otherwise the project landing (or Home for the Global scope).
 */
export async function dockForScopeEntry(
  projectId: string | null,
  currentDock?: DockPointer | null,
  fallback?: DockPointer,
): Promise<DockPointer> {
  const tabs = (await tabManager.snapshotOrRefresh()).filter((t) => tabInProject(t, projectId));
  const known = tabs.filter(tabHasRecency);
  const elsewhere = await Promise.all(known.map((t) => resumesElsewhere(t, projectId)));
  const next = tabManager.resolveNext(known.filter((_, i) => !elsewhere[i]));
  // A Vibe sub-tab resumes inside its Vibe tab, not as a bare top-level page.
  const host = next?.parent_tab_id ? tabs.find((t) => t.id === next.parent_tab_id) : null;
  const dock = resumeDock(host ?? next, tabs);
  if (dock) return scopedToEntry(dock, projectId);
  if (fallback) return scopedToEntry(fallback, projectId);

  if (isScopeKeyedView(currentDock?.viewType)) {
    return new DockPointer(currentDock.viewType, '').withScopeFilter(
      projectId == null ? allScope() : projectScope(projectId),
    );
  }
  // Global entry states its scope EXPLICITLY, Home included — every other
  // branch above already does. An unscoped context-neutral dock is the one
  // shape `adoptScopeProject` reads as "restore the remembered project", so a
  // bare Home would pull the caller back into the project they asked to leave.
  return projectId == null ? globalHomeDock() : DockPointer.forProject(projectId);
}

/** A tab's dock as the UI class. `Tab.dockPointer` is the parsed stored JSON —
 *  hydrate it, or callers chaining `withOption` (`withHomePage`) throw on a plain object.
 *  With `host`, the tab's address inside that host tab. */
export function tabDock(tab: Tab | null | undefined, host?: Tab): DockPointer | null {
  const dock = tab?.dockPointer ? new DockPointer(tab.dockPointer) : null;
  const session = host?.dockPointer?.pointer;
  return dock && session ? dock.nestedInVibe(session) : dock;
}

/**
 * Where reopening `tab` lands. A Vibe (host) tab resumes on whatever was last on
 * screen inside it — its Display or the most recently landed sub-tab — read off
 * the `last_active_at` stamp every landing writes. Any other tab is its own dock.
 */
export function resumeDock(tab: Tab | null | undefined, tabs: readonly Tab[]): DockPointer | null {
  const dock = tabDock(tab);
  if (!tab || !dock?.pointer || !tabHostFor(dock.viewType)) return dock;
  const at = (t: Tab) => Number(t.last_active_at) || Date.parse(String(t.last_active_at)) || 0;
  const child = childrenOfTab(tabs, tab.id).reduce<Tab | null>(
    (best, c) => (at(c) > (best ? at(best) : at(tab)) ? c : best),
    null,
  );
  return tabDock(child, tab) ?? dock;
}

/**
 * The scope's KNOWN last-active top-level tab — what the bar's "Back to tabs"
 * returns to. Same rule as {@link dockForScopeEntry}: only `last_active_at`-stamped
 * tabs count, never a strip-order guess. Pure (it never consumes the manager's
 * pending intent), so it is safe as a store selector.
 */
export function lastKnownTab(tabs: readonly Tab[], projectId: string | null): Tab | null {
  return resolveNextTabPure({ tabs: topLevelTabsForProject(tabs, projectId).filter(tabHasRecency) }).tab;
}

/**
 * A resumed tab's dock, carrying the project being entered in its URL. A stored
 * pointer holds identity only, so a context-neutral tab resumed bare names no
 * project and the switch never happens; an entity-owned dock still corrects it
 * from its own entity (not an asset or a conversation: `keepProject`), and a dock
 * that already has a scope keeps it.
 * (Not `placeDockInProject`: that one skips entity docks, which need it too.)
 */
function scopedToEntry(dock: DockPointer, projectId: string | null): DockPointer {
  if (projectId == null || dock.scopeFilter) return dock;
  return dock.withScopeFilter(projectScope(projectId));
}

/**
 * Home carrying the all-scope — where the Global scope lands when it has no
 * tab left. A BARE Home is a different place: with no scope and no project its
 * loader restores the remembered project (`adoptScopeProject` → `setupProject`),
 * silently re-entering a project the moment the Global scope is emptied.
 */
export function globalHomeDock(): DockPointer {
  return DockPointer.forHome().withScopeFilter(allScope());
}

/**
 * THE landing rule when the tab(s) on screen close — the strip's X and a vibe-only
 * session's Close: another of the scope's top-level tabs; when the project's last one
 * closed, the project's HOME — its home agent when one is configured, else the tabless
 * home (`goHome({ homePage: true })`, the Home button's own path; closing the home
 * agent's own chat lands on the plain home rather than reopening it).
 *
 * `tabs` are the candidates — the project's own unless the caller's strip shows another
 * scope. Never workspace children: landing on the child of a tab being closed would go
 * nowhere.
 */
export function landAfterClose(
  navigation: Pick<NavigationActions, 'openDock' | 'goHome'>,
  closing: readonly Tab[],
  projectId: string | null,
  tabs: readonly Tab[] = tabManager.lifecycle.excludeClosing(
    topLevelTabsForProject(tabManager.getSnapshot(), projectId),
  ),
  cause?: CauseHint,
): void {
  const closingIds = new Set(closing.map((t) => t.id));
  const remaining = tabs.filter((t) => !closingIds.has(t.id));
  const next = resumeDock(tabManager.resolveNext(remaining), tabManager.getSnapshot());
  if (next) navigation.openDock(next, undefined, { topLevel: true, cause });
  else if (projectId) navigation.goHome({ homePage: true, cause });
  else navigation.openDock(globalHomeDock(), undefined, { cause });
}

/**
 * Leave the current project scope: resolve the Global destination, then drop
 * the project from context. Returns the dock for the caller to navigate to.
 *
 * The context write lives here, not in the destination's loader, because the
 * URL cannot carry the distinction. `adoptScopeProject` never writes the
 * project for a globally-scoped dock, and it cannot start: `scope-mode=all` on
 * a browse surface is also what its own "All" scope chip produces, and clearing
 * there would eject a user who merely widened a filter — and disable the chip
 * that takes them back. Nor does "is the view scope-keyed" separate the two:
 * leaving a project FROM Assets/Explorer/Desktop deliberately stays on that
 * surface re-scoped (see above), so both arrive as the same scope-keyed,
 * all-scoped dock. No loader will ever own this write; the verb that ends the
 * membership does, and it is named so the next "leave the project" affordance
 * calls it instead of rediscovering it.
 */
export async function leaveProjectScope(currentDock?: DockPointer | null): Promise<DockPointer> {
  // Resolve while the caller's rows still exist, and clear BEFORE it navigates,
  // so no loader races the write.
  const dock = await dockForGlobalEntry(currentDock);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, null);
  return dock;
}

/** Enter a project scope. Thin alias of {@link dockForScopeEntry}. */
export function dockForProjectEntry(projectId: string, currentDock?: DockPointer | null): Promise<DockPointer> {
  return dockForScopeEntry(projectId, currentDock);
}

/** Enter the Global (projectless) scope. Thin alias of {@link dockForScopeEntry}. */
export function dockForGlobalEntry(currentDock?: DockPointer | null): Promise<DockPointer> {
  return dockForScopeEntry(null, currentDock);
}

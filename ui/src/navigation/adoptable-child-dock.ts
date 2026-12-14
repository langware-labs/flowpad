import { DockPointer } from './DockPointer';
import { isContentAssetDock } from './content-asset-dock';
import { AssetMode } from './asset-doc-types';
import { ViewType, viewHostsTabs } from '@src/types/ViewType';

/**
 * A PLAIN shell dock — a terminal, not a session anchor.
 *
 * The process's own dock is ALSO `ViewType.SHELL` (pointer
 * `agentic_process-<id>`): that tab is the workspace ANCHOR the vibe layout is
 * mounted over, and adopting it would nest a workspace inside itself — the
 * shell-under-display corruption the parent invariant exists to prevent. A bare
 * `<id>` pointer addresses a Shell too (see
 * `DockPointer.terminalTargetTypeIdForShellPointer`), so the test is "not the
 * process", not "starts with shell-". `new_terminal` is the launcher landing,
 * which redirects into a real shell before any tab is materialized.
 */
export function isPlainShellDock(dock: DockPointer): boolean {
  if (dock.viewType !== ViewType.SHELL) return false;
  const pointer = dock.pointer?.trim();
  if (!pointer || pointer === 'new_terminal') return false;
  return !DockPointer.isAgenticProcessPointer(pointer);
}

/** A project's Deployments page: addressed under the project, but a page of it, not the project anchor. */
function isProjectDeploymentsDock(dock: DockPointer): boolean {
  return (
    dock.viewType === ViewType.PROJECT &&
    DockPointer.splitProjectPointer(dock.pointer).assetSubPointer === (AssetMode.PROJECT_DEPLOYMENTS as string)
  );
}

/**
 * May this dock join a mounted workspace as a CHILD (`Tab.parent_tab_id`)?
 *
 * Content assets/files, plus a plain terminal: a shell opened from inside the
 * vibe workspace is content in its display area, the same as a file, and the
 * display pane already renders one (`ContentPanel`'s `ViewType.SHELL` case).
 * Navigation surfaces (assets lists, project home, explorer) and workspace
 * anchors (the process dock, a project dock) are navigations AWAY and stay out.
 *
 * Deliberately SEPARATE from `isContentAssetDock`, which answers a different
 * question — "is this a single asset surface" — and drives asset-specific
 * behavior: the `AssetVibeWorkspace` host switch and shell-dock scope seeding.
 * Widening that predicate to cover terminals would silently change both. The
 * backend mirrors this allow-list in `_pointer_is_adoptable_child` (tab.py).
 */
export function isAdoptableChildDock(dock: DockPointer, opts: { shown?: boolean } = {}): boolean {
  if (isContentAssetDock(dock) || isPlainShellDock(dock)) return true;
  // Where the agent built here runs: opening one of its deployments keeps the chat beside it.
  if (isProjectDeploymentsDock(dock)) return true;
  // A running app or a web page is workspace CONTENT, like a file or a terminal —
  // the deliverable, not a navigation away from one. Listed explicitly rather than
  // left to the `shown` widening below so a user who promotes a shown app to its
  // own tab, or opens a terminal link in Vibe, keeps it inside the workspace
  // instead of ejecting it to the top level. The backend allows both through the
  // addressable-screen fallback in `_pointer_is_adoptable_child`, so the two sides
  // already agree.
  if (dock.viewType === ViewType.APP || dock.viewType === ViewType.WEB_APP) return !!dock.pointer?.trim();
  // A dock the AGENT showed is workspace content by intent, even when it is a
  // navigation surface: `flow show view events` means "here is a screen for
  // this session", not "leave". A dock the USER navigated to keeps the narrower
  // test above, so the rule only widens where the intent is explicit.
  //
  // Workspace ANCHORS stay denied either way — adopting the process dock or a
  // project dock is the nesting corruption this predicate exists to prevent,
  // and no `shown` flag may override it.
  return !!opts.shown && !isWorkspaceAnchorDock(dock);
}

/** The docks a workspace is MOUNTED OVER, which can never be its own children:
 *  a project, a process (in any presentation), and any HOST tab — which is what
 *  keeps nesting one level deep (`navigation/tab-hosts.ts`). */
export function isWorkspaceAnchorDock(dock: DockPointer): boolean {
  if (dock.viewType === ViewType.PROJECT) return true;
  if (viewHostsTabs(dock.viewType)) return true;
  return dock.viewType === ViewType.SHELL && DockPointer.isAgenticProcessPointer(dock.pointer?.trim() ?? '');
}

/**
 * Is this dock a tab OF the Vibe workspace named in its URL (`host`)? Anything opened inside a
 * workspace is, except a workspace anchor and an Assets list (one tab per scope). Such a tab is
 * its OWN row per workspace (`DockPointer.tabHash` appends `|@<host>`), so an app the agent loads
 * and the same app opened from the Apps menu are two tabs, never one row moving between them.
 */
export function isWorkspaceChildDock(dock: DockPointer): boolean {
  return !!dock.hostProcessId && isAdoptableChildDock(dock, { shown: dock.viewType !== ViewType.ASSETS });
}

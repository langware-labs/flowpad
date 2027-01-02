import type { CauseHint, ShowTarget } from '@sdk';
import { isAdoptableChildDock } from './adoptable-child-dock';
import { DockPointer } from './DockPointer';
import { dockForDisplayTarget } from './display-target-pointer';

import { shellIdFromShowTarget } from './shell-show-target';
import type { NavigationActions } from './NavigationActions';

/**
 * The address a `flow show` target takes inside a workspace, or null when it has
 * none — the single definition of "what the active display can address".
 *
 * Shared by the two paths that must never disagree: the live show
 * ({@link openActiveDisplay}) and the cold-entry restore
 * (`restoreDisplayRedirect` in `load-shell.ts`). They used to hold two copies of
 * these four rules, kept in step by a comment; a fifth target kind would have made
 * a reload and a live show land in different places.
 *
 * Null for a WORKSPACE target — another session or a project ({@link opensOutsideWorkspace}):
 * it has a workspace of its own, so restoring it would replace the host on every entry and
 * lock the user out of the host's tab.
 *
 * Null for a session — a shell or another process, as any target kind (an
 * address, not content — it is hosted as its own child tab, the same way a
 * journey's `open_terminal` act reaches the workspace), and for
 * a target that addresses nothing openable (an entity type with no editor and no path — a real answer; the
 * target still lives in the display history).
 */
export function activeDisplayDock(
  target: ShowTarget | null | undefined,
  { host, projectId }: { host: string | null; projectId: string | null },
): DockPointer | null {
  if (!target) return null;
  const dock = dockForDisplayTarget(target);
  if (!dock || DockPointer.isSessionView(dock.viewType) || opensOutsideWorkspace(dock)) return null;

  // Rebase onto the host's project before anything else. A bare ASSETS dock is
  // SCOPE-KEYED — `tabHash` folds every sub-pointer of a scope into one tab — so an
  // un-rebased document would hijack that scope's existing Assets tab and rename it
  // instead of getting an identity of its own.
  return DockPointer.rebaseAssetsOntoProject(dock, projectId).nestedInVibe(host);
}

/** Does a shown dock open as a tab of its own, never inside the workspace of the session that showed it? */
export function opensOutsideWorkspace(dock: DockPointer): boolean {
  return !isAdoptableChildDock(dock, { shown: true });
}

export interface OpenActiveDisplayArgs {
  target: ShowTarget;
  navigation: NavigationActions;
  /** The workspace host, as the POINTER form `agentic_process-<uuid>`. */
  host: string | null;
  /** The host process's project, for rebasing an assets-shaped dock. */
  projectId: string | null;
  /** The dock currently on screen, to skip a no-op commit. */
  currentDock: DockPointer | null;
  /**
   * PUSH this one instead of replacing. True for the first show after a mount:
   * with pure replace the first show would overwrite the URL the user arrived on,
   * so Back would leave the workspace entirely instead of returning to it.
   */
  push?: boolean;
  /** Why it is shown (`ShowPlacement.cause`). */
  cause?: CauseHint;
}

/**
 * Point a vibe workspace's DISPLAY at a `flow show` target — by navigating.
 *
 * This is the whole of "show" in vibe. The display used to be React state pinned by
 * an entity event, restored from `context_data.last_shown` on mount, with three
 * delivery channels and a freshness baseline to keep them from fighting. It is now
 * one navigation: the URL names the deliverable, and the route renders it. Reload,
 * Back, share and popout come for free because they were never display features —
 * they are URL features the display was opting out of.
 *
 * Returns whether it handled the target (see {@link activeDisplayDock} for what
 * has no address).
 */
export function openActiveDisplay({
  target,
  navigation,
  host,
  projectId,
  currentDock,
  push = false,
  cause,
}: OpenActiveDisplayArgs): boolean {
  const shellId = shellIdFromShowTarget(target);
  if (shellId) {
    void navigation.openShellInVibe(shellId, host, cause);
    return true;
  }

  const placed = activeDisplayDock(target, { host, projectId });
  if (!placed) return false;

  // Same target twice is not a no-op upstream — the caller still bumps its cache
  // key, which is how a rebuild behind an unchanged URL still reloads. It is only
  // the NAVIGATION that would be redundant.
  if (currentDock?.equals(placed)) return true;

  if (push) navigation.openDock(placed, undefined, { cause });
  else navigation.replaceDock(placed, cause);
  return true;
}

import { sessionIdForDock } from '@src/contexts/view-mode-context';
import type { DockPointer } from './DockPointer';
import { DockLayout } from './dock-layout';

/**
 * The ONE agent session whose transport follows the view mode on screen, and
 * whether it may switch now — pure, so "which session" has one answer however
 * many components draw it.
 */
export interface OnScreenSessionInput {
  dock: DockPointer | null;
  /** `resolveDockLayout`'s answer for `dock`. */
  layout: DockLayout;
  /** The Vibe workspace session's process (`useVibeWorkspaceSession`), if any. */
  vibeProcessId: string | null;
  /** Sessions a terminal panel is showing right now → its runtime is started (`active-panels.ts`). */
  activePanels: ReadonlyMap<string, boolean>;
}

export interface OnScreenSession {
  processId: string;
  /** Its panel does not have it running (still starting, or the start failed): a mode change waits. */
  held: boolean;
}

export function onScreenSession({
  dock,
  layout,
  vibeProcessId,
  activePanels,
}: OnScreenSessionInput): OnScreenSession | null {
  // A workspace (Vibe's own, or the chat beside an asset) shows its host session.
  if (layout === DockLayout.VIBE_WORKSPACE || layout === DockLayout.ASSET_WORKSPACE) {
    return vibeProcessId ? { processId: vibeProcessId, held: false } : null;
  }
  if (layout !== DockLayout.CONTENT || !dock) return null;
  const processId = sessionIdForDock(dock);
  if (!processId) return null;
  // A session tab is on screen once its terminal panel is the active one.
  const ready = activePanels.get(processId);
  return ready === undefined ? null : { processId, held: !ready };
}

import { useIsVibe } from '@src/contexts/view-mode-context';
import type { DockPointer } from '@src/navigation/DockPointer';
import { resolveDockLayout, type DockLayoutDecision } from '@src/navigation/dock-layout';
import { useCurrentDock } from '@src/navigation/useDockNavigation';
import { useVibeWorkspaceSession, type VibeWorkspaceSession } from './use-vibe-workspace-session';

export interface ResolvedDockLayout extends DockLayoutDecision {
  dock: DockPointer | null;
  /** The workspace session the address rests on (`useVibeWorkspaceSession`), if any. */
  vibeSession: VibeWorkspaceSession | null;
}

/**
 * The layout the address resolves to (`resolveDockLayout`) with the inputs it was
 * resolved from — ONE read for the page that renders it and for the root-level
 * readers beside it (the terminal pool, the transport sync), so they cannot
 * disagree about which layout is on screen.
 */
export function useDockLayout(): ResolvedDockLayout {
  const dock = useCurrentDock() ?? null;
  const isVibe = useIsVibe();
  const vibeSession = useVibeWorkspaceSession();
  return { dock, vibeSession, ...resolveDockLayout({ dock, isVibe, hasVibeSession: !!vibeSession }) };
}

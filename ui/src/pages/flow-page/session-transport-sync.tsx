import { useMemo, useSyncExternalStore } from 'react';
import { AgenticProcess, TypeId } from '@sdk';
import { useIsVibe } from '@src/contexts/view-mode-context';
import { useEntity } from '@src/hooks/entity-hooks';
import { resolveDockLayout } from '@src/navigation/dock-layout';
import { onScreenSession } from '@src/navigation/on-screen-session';
import { useCurrentDock } from '@src/navigation/useDockNavigation';
import { activePanels, subscribeActivePanels } from '@src/components/terminal/active-panels';
import { useProcessSurface } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { useVibeWorkspaceSession } from './use-vibe-workspace-session';

/**
 * Keeps the transport of the session on screen aligned with the view mode — the
 * ONE caller of `useProcessSurface`, mounted once above every layout. Which
 * session that is, is `onScreenSession`; the layouts themselves report nothing.
 */
export function SessionTransportSync(): null {
  const dock = useCurrentDock();
  const isVibe = useIsVibe();
  const vibeSession = useVibeWorkspaceSession();
  const panels = useSyncExternalStore(subscribeActivePanels, activePanels);
  const { layout } = resolveDockLayout({ dock, isVibe, hasVibeSession: !!vibeSession });
  const session = onScreenSession({
    dock,
    layout,
    vibeProcessId: vibeSession?.processId ?? null,
    activePanels: panels,
  });
  const processId = session?.processId ?? null;
  const typeId = useMemo(() => (processId ? new TypeId(AgenticProcess.type, processId) : null), [processId]);
  const { data: process } = useEntity<AgenticProcess>(typeId, { enabled: !!typeId });
  useProcessSurface({ process: process ?? null, canSwitch: !session?.held, subscribeToProcess: false });
  return null;
}

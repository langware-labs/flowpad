import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { AgenticProcess, tabManager, TypeId, WorkerMode } from '@sdk';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { rememberedViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { useEntity } from '@src/hooks/entity-hooks';
import { useIsVibeOnlySession } from '@src/hooks/use-launching-agent';
import { onScreenSession } from '@src/navigation/on-screen-session';
import { activePanels, subscribeActivePanels } from '@src/components/terminal/active-panels';
import { useProcessSurface } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { useDockLayout } from './use-dock-layout';

/**
 * Keeps the transport of the session on screen aligned with what the screen
 * states — the ONE caller of `useProcessSurface`, mounted once above every
 * layout. Which session that is, is `onScreenSession`; the layouts themselves
 * report nothing.
 *
 * A tab states its view mode's transport. A workspace states none: it shows the
 * session on whichever it is on, and Chat / Terminal are picked inside it. The
 * exception is a vibe-only agent's session — its workspace has no Terminal | Chat
 * switch, so it still states the chat. Which of the two it is, is known before
 * the first report: a request is answered once, so a guess could not be corrected.
 */
export function SessionTransportSync(): null {
  const { dock, layout, vibeSession } = useDockLayout();
  const panels = useSyncExternalStore(subscribeActivePanels, activePanels);
  const session = onScreenSession({
    dock,
    layout,
    vibeProcessId: vibeSession?.processId ?? null,
    activePanels: panels,
  });
  const processId = session?.processId ?? null;
  const typeId = useMemo(() => (processId ? new TypeId(AgenticProcess.type, processId) : null), [processId]);
  const { data: process } = useEntity<AgenticProcess>(typeId, { enabled: !!typeId });
  // A second window can change the workspace under this address. Follow the
  // acknowledged layout without driving this worker back onto a stale transport.
  const { navigation } = useDockNavigation();
  const inWorkspace = !!session?.workspace;
  const tab = processId ? tabManager.sessionTab(processId) : null;
  const saved = rememberedViewMode({ last_mode: tab?.session_mode });
  const stale = !!saved && !!dock && (inWorkspace ? saved !== ViewMode.Vibe : saved !== dock.viewMode);
  useEffect(() => {
    if (!stale || !dock || !tab || tabManager.isTransitioning(tab.id) || !navigation.here.equals(dock)) return;
    const destination = dock.hostProcessId ? dock.withHost(null).withViewMode(null) : dock.withViewMode(saved);
    navigation.openDock(destination, undefined, {
      replace: true,
      topLevel: true,
      cause: { actor: 'system', trigger: 'sync', source: 'layout changed elsewhere' },
    });
  }, [dock, navigation, saved, stale, tab]);
  const chatOnly = useIsVibeOnlySession(inWorkspace ? process : null);
  useProcessSurface({
    process: stale || (inWorkspace && chatOnly === undefined) ? null : (process ?? null),
    canSwitch: !session?.held,
    subscribeToProcess: false,
    workspace: inWorkspace ? (chatOnly ? WorkerMode.CLI : null) : undefined,
  });
  return null;
}

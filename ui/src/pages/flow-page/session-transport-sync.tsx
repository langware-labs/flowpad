import { useMemo, useSyncExternalStore } from 'react';
import { AgenticProcess, TypeId, WorkerMode } from '@sdk';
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
 * exception is a vibe-only agent's session — it has no switch to come back with,
 * so its workspace still states the chat. Which of the two it is, is known before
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
  const inWorkspace = !!session?.workspace;
  const chatOnly = useIsVibeOnlySession(inWorkspace ? process : null);
  useProcessSurface({
    process: inWorkspace && chatOnly === undefined ? null : (process ?? null),
    canSwitch: !session?.held,
    subscribeToProcess: false,
    workspace: inWorkspace ? (chatOnly ? WorkerMode.CLI : null) : undefined,
  });
  return null;
}

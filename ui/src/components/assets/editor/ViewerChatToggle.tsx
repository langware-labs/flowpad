import { ProcessKind } from '@sdk';
import React, { createContext, useContext, useLayoutEffect, useMemo, useState } from 'react';
import { useInRouterContext } from 'react-router';
import { useProcessesForTarget } from '@src/components/entity-execution-panel/hooks/useProcessesForTarget';
import { VibeSwitch } from '@src/components/view-mode/VibeSwitch';
import { contentAssetTargetForDock, offersDocChat } from '@src/navigation/content-asset-dock';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

interface SlotState {
  available: boolean;
  /** Chats about the doc on screen — read once per viewer, here, not per toggle. */
  count: number;
  claim: () => () => void;
}

const SlotContext = createContext<SlotState | null>(null);

/**
 * The viewer's way into Vibe — the same `VibeSwitch` a session tab has, here for
 * "this doc beside its chat" (`enterVibe({ doc })`). The badge counts the chats
 * about this doc. Inside Vibe there is none: the workspace's own switch is the exit.
 */
function ViewerChatToggle({ count }: { count: number }) {
  const { currentDock } = useDockNavigation();
  return currentDock ? <VibeSwitch target={{ doc: currentDock }} count={count} /> : null;
}

/** True when the viewer on screen offers "chat with this doc". False outside an
 *  asset viewer (`ViewerChatSlotProvider`), so a header rendered alone stays as it was. */
export function useViewerChatAvailable(): boolean {
  return useContext(SlotContext)?.available ?? false;
}

/** Where a viewer's header puts the Chat toggle (its trailing actions). Claims the
 *  slot, so `ViewerChatSlotProvider` does not draw its fallback strip as well. */
export function ViewerChatSlot() {
  const ctx = useContext(SlotContext);
  const available = !!ctx?.available;
  useLayoutEffect(() => (available ? ctx?.claim() : undefined), [ctx, available]);
  return available && ctx ? <ViewerChatToggle count={ctx.count} /> : null;
}

/**
 * Wraps every asset viewer (mounted once, in `AssetEditorRouter`). A viewer with
 * a header renders `<ViewerChatSlot/>` in it; a viewer without one gets the toggle
 * in a thin right-aligned strip above it, so every viewer has the control.
 * Outside a router (an editor rendered on its own) there is no dock, so no toggle.
 */
export function ViewerChatSlotProvider({ children }: { children: React.ReactNode }) {
  return useInRouterContext() ? <RoutedSlotProvider>{children}</RoutedSlotProvider> : <>{children}</>;
}

function RoutedSlotProvider({ children }: { children: React.ReactNode }) {
  const [claims, setClaims] = useState(0);
  const { currentDock, windowMode } = useDockNavigation();
  // Not inside a workspace: its strip already carries the switch (one exit per screen).
  const available = !!currentDock && !windowMode && !currentDock.hostProcessId && offersDocChat(currentDock);
  const target = available ? contentAssetTargetForDock(currentDock)?.targetVfsPath : undefined;
  const { processes } = useProcessesForTarget(target, { enabled: available, processType: ProcessKind.Chat });
  const count = processes.length;
  const claim = useMemo(
    () => () => {
      setClaims((n) => n + 1);
      return () => setClaims((n) => n - 1);
    },
    [],
  );
  const value = useMemo(() => ({ available, count, claim }), [available, count, claim]);
  return (
    <SlotContext.Provider value={value}>
      <div className="flex h-full min-h-0 flex-col">
        {available && claims === 0 && (
          <div className="flex h-8 flex-shrink-0 items-center justify-end border-b px-2" data-testid="viewer-chat-strip">
            <ViewerChatToggle count={count} />
          </div>
        )}
        <div className="min-h-0 flex-1">{children}</div>
      </div>
    </SlotContext.Provider>
  );
}

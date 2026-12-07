import { useEffect, useState } from 'react';
import type { AgenticProcess } from '@sdk';
import { sessionPane } from '@src/navigation/session-pane';
import { useSessionSurface } from '@src/contexts/view-mode-context';
import { useSurfaceSwitchWait } from './use-process-surface';

interface SessionPaneState {
  /** Headless (`pty_mode === false`): no PTY to skin, so the xterm is not mounted at all. */
  isHeadless: boolean;
  /** The chat pane is the one shown (`sessionPane`). */
  showSimpleChat: boolean;
  /** The chat pane is in the tree — shown or hidden. */
  mountChatPane: boolean;
}

/**
 * Which pane one terminal panel shows, and whether its chat pane is mounted.
 * The xterm stays mounted underneath the chat (same session, same PTY), so a
 * switch between them never resets the terminal.
 */
export function useSessionPane(
  process: AgenticProcess | null | undefined,
  { embedded, active }: { embedded: boolean; active: boolean },
): SessionPaneState {
  const surface = useSessionSurface();
  const switchWait = useSurfaceSwitchWait(process?.id);
  const hasProcess = !!process;
  const isHeadless = !embedded && hasProcess && !!process.isHeadless;
  const showSimpleChat = sessionPane({ surface, embedded, hasProcess, headless: isHeadless, switchWait }) === 'chat';
  // The chat pane is a full render of the transcript (a 600-row chat ≈ 4 s). The surface
  // is GLOBAL — one view mode for the whole app — so every pooled panel, shown or not,
  // used to mount its pane when the mode flipped to chat and unmount it on the way back:
  // 11 s with three long chats pooled, on every switch between a chat tab and a terminal
  // tab (FLOWPAD-2193). A panel now mounts its pane the first time it is SHOWN as chat and
  // keeps it: when the surface moves on the pane is hidden, not rebuilt, so a flip is a
  // visibility change. `chatMounted` only ever goes true.
  //
  // Also not for a panel that is merely LEFT: on a switch the surface follows the NEW url
  // at once while the pool still lists the OLD panel as shown, and that panel's own mode
  // reconcile can flap its transport for a commit — either looked like "active in chat"
  // and mounted a 1373-row pane on the wrong tab. `active` drops on the next commit, which
  // cancels this frame.
  const [chatMounted, setChatMounted] = useState(false);
  const wantsChatMount = !chatMounted && showSimpleChat && active && hasProcess;
  useEffect(() => {
    if (!wantsChatMount) return;
    const frame = requestAnimationFrame(() => setChatMounted(true));
    return () => cancelAnimationFrame(frame);
  }, [wantsChatMount]);
  return { isHeadless, showSimpleChat, mountChatPane: chatMounted && hasProcess };
}

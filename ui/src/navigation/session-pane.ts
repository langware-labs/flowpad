import { WorkerMode } from '@sdk/process/agentic-types';
import type { TransportWait } from '@sdk/process/transport/transport-machine';
import type { SessionSurface } from '@src/contexts/view-mode-context';

export interface SessionPaneInput {
  surface: SessionSurface;
  /** A terminal embedded in another view (the chat side panel): always the xterm. */
  embedded: boolean;
  /** An agent session, as opposed to a shell-only tab. */
  hasProcess: boolean;
  /** The session is on the headless transport: there is no PTY to draw. */
  headless: boolean;
  /** A requested transport switch is held back (`useSurfaceSwitchWait`). */
  switchWait: TransportWait | null;
}

/**
 * The pane a session's tab shows. Chat and the terminal are mutually exclusive:
 *
 *  - Only the `chat` surface FORCES the pane. While its switch has to wait (the
 *    agent is mid-turn, or background work still runs in the PTY) the terminal
 *    stays up, instead of a chat whose prompts would land in a terminal nobody
 *    sees.
 *  - Any other surface follows the session's own transport — including `vibe`,
 *    which reaches a tab only when the surfaces disagree (a popped-out window, a
 *    mode-less process URL): pinning the chat there would draw it over the live
 *    PTY of a task-runner process.
 */
export function sessionPane({
  surface,
  embedded,
  hasProcess,
  headless,
  switchWait,
}: SessionPaneInput): 'chat' | 'terminal' {
  if (embedded || !hasProcess) return 'terminal';
  if (surface === 'chat') return switchWait ? 'terminal' : 'chat';
  return headless ? 'chat' : 'terminal';
}

export interface WorkspacePaneInput {
  /** The entity says the session runs on a PTY (`pty_mode === true`) — the ASKED transport while
   *  a switch is in flight. A session not loaded yet is not on one. */
  onPty: boolean;
  /** The transport a switch in flight is taking the session to (`transportSwitching`), or null. */
  switchingTo: WorkerMode | null;
}

/**
 * The pane a workspace shows for its session: the transport the session is
 * CONFIRMED on. A switch stages the asked transport on the entity before the
 * server answers, so while one is in flight the pane is the one being LEFT:
 *
 *  - a terminal mounted on a staged PTY starts it (`open`) — and still does
 *    after the switch was refused, beside the chat worker that never ended;
 *  - a chat drawn on a staged headless sits over a PTY the server may refuse
 *    to end.
 *
 * A session not loaded yet shows the chat, which draws its own loading state:
 * mounting a terminal starts one.
 */
export function workspacePane({ onPty, switchingTo }: WorkspacePaneInput): 'chat' | 'terminal' {
  if (switchingTo === WorkerMode.Interactive) return 'chat';
  if (switchingTo === WorkerMode.CLI) return 'terminal';
  return onPty ? 'terminal' : 'chat';
}

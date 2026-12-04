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

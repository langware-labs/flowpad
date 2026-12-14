import type { ReactNode } from 'react';
import type { AgenticProcess } from '@sdk';
import { useTransportSwitching } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { TerminalSlot } from '@src/components/terminal/TerminalSlot';
import { workspacePane } from '@src/navigation/session-pane';

interface WorkspaceSessionPaneProps {
  /** The session the workspace hosts; null while its entity loads. */
  process: AgenticProcess | null | undefined;
  /** The session's own tab (`tabHash`) — whose terminal the pane shows. */
  tabKey: string | null;
  /** The session's chat, drawn while it runs as one. */
  chat: ReactNode;
}

/**
 * One session's pane inside a workspace layout: its chat, or its terminal —
 * whichever transport the session is CONFIRMED on (`workspacePane`). The
 * terminal is the pooled one, the same runtime the session's tab shows, held
 * through an adopt slot: only that panel moves into the pane.
 */
export function WorkspaceSessionPane({ process, tabKey, chat }: WorkspaceSessionPaneProps) {
  const switchingTo = useTransportSwitching(process?.id);
  const pane = workspacePane({ onPty: process?.pty_mode === true, switchingTo });
  if (pane === 'chat') return <>{chat}</>;
  return (
    <div className="relative h-full w-full overflow-hidden" data-testid="workspace-terminal-pane">
      <TerminalSlot adopt tabKey={tabKey ?? ''} />
    </div>
  );
}

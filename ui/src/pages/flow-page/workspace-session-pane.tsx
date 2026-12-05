import type { ReactNode } from 'react';
import { TerminalSlot } from '@src/components/terminal/TerminalSlot';

interface WorkspaceSessionPaneProps {
  /** Which pane the session is drawn in (`sessionPane`, navigation/session-pane.ts). */
  pane: 'chat' | 'terminal';
  /** The session's own tab (`tabHash`) — whose terminal the pane shows. */
  tabKey: string | null;
  /** The session's chat, drawn when `pane` is `chat`. */
  chat: ReactNode;
}

/**
 * One session's pane inside a workspace layout: its chat, or its terminal. The
 * terminal is the pooled one — the same runtime the session's tab shows — so
 * moving between the two layouts never rebuilds it.
 */
export function WorkspaceSessionPane({ pane, tabKey, chat }: WorkspaceSessionPaneProps) {
  if (pane === 'chat') return <>{chat}</>;
  return (
    <div className="relative h-full w-full overflow-hidden">
      <TerminalSlot tabKey={tabKey ?? ''} />
    </div>
  );
}

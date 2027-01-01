import { TerminalPool } from '@src/components/terminal/TerminalPool';
import { workspacePanelKey } from '@src/navigation/on-screen-session';
import { useDockLayout } from './use-dock-layout';

/**
 * The terminal pool, told which panel the workspace on screen hosts. Read from
 * the address in the SAME render the URL changed (the pool's own rule for its
 * URL key); the pool itself knows nothing of pages or layouts.
 */
export function PooledTerminals() {
  const { layout, assetChatBeside, vibeSession } = useDockLayout();
  return <TerminalPool hostedKey={workspacePanelKey(layout, assetChatBeside, vibeSession?.processDock)} />;
}

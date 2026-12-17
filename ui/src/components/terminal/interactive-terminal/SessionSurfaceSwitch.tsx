import type { AgenticProcess } from '@sdk';
import { VibeSwitch } from '@src/components/view-mode/VibeSwitch';

/**
 * The session's Vibe switch — the workspace LAYOUT, in or out (`VibeSwitch`, the
 * one control every tab enters and leaves Vibe with). It never changes what the
 * session runs as: in opens the workspace around it, out goes to the session's
 * tab in the mode it runs as.
 *
 * What the session RUNS AS (Terminal | Chat) is not here: it is the rail's
 * SessionSurfaceRailButton, the one switch for it, Vibe open or closed.
 *
 * `workspace`: drawn inside a workspace, as opposed to the session's own tab.
 */
export function SessionSurfaceSwitch({ process, workspace = false }: { process: AgenticProcess; workspace?: boolean }) {
  return (
    <div className="flex items-center gap-1" data-testid="session-surface-switch">
      <VibeSwitch target={{ processId: process.id }} workspace={workspace} />
    </div>
  );
}

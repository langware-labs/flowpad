import { useMemo, type ReactNode } from 'react';
import { PrefKey, type AgenticProcess } from '@sdk';
import type { ColVisibility, TraceFilters } from '@src/components/terminal/interactive-terminal/InteractiveTerminal';
import { ProcessToolbar, type WorkspaceBar } from '@src/components/terminal/interactive-terminal/ProcessToolbar';
import { useTransportSwitching } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { TerminalSlot } from '@src/components/terminal/TerminalSlot';
import { usePreference } from '@src/hooks/use-preference';
import { useShell } from '@src/hooks/useShell';
import { workspacePane } from '@src/navigation/session-pane';

interface WorkspaceSessionPaneProps {
  /** The session the workspace hosts; null while its entity loads. */
  process: AgenticProcess | null | undefined;
  /** The session's own tab (`tabHash`) — whose terminal the pane shows. */
  tabKey: string | null;
  /** The session's chat, drawn while it runs as one. */
  chat: ReactNode;
  /** The bar's New: starts a new build. */
  onNewBuild: () => void;
  /** A new build is being created; New waits for it. */
  newBuildPending: boolean;
}

/**
 * One session's pane inside a workspace layout: the session's bar (the same
 * ProcessToolbar its own tab shows), then its chat or its terminal — whichever
 * transport the session is CONFIRMED on (`workspacePane`). The terminal is the
 * pooled one, the same runtime the session's tab shows, held through an adopt
 * slot: only that panel moves into the pane.
 */
export function WorkspaceSessionPane({ process, tabKey, chat, onNewBuild, newBuildPending }: WorkspaceSessionPaneProps) {
  const switchingTo = useTransportSwitching(process?.id);
  const pane = workspacePane({ onPty: process?.pty_mode === true, switchingTo });
  // `session-window`: entering or leaving Vibe, the full-size session shrinks into
  // this pane and grows back out of it (index.css).
  return (
    <div className="session-window relative flex h-full w-full flex-col overflow-hidden">
      {process && (
        <WorkspaceSessionBar
          process={process}
          terminal={pane === 'terminal'}
          onNew={onNewBuild}
          newPending={newBuildPending}
        />
      )}
      <div className="min-h-0 flex-1">
        {pane === 'chat' ? (
          chat
        ) : (
          <div className="relative h-full w-full overflow-hidden" data-testid="workspace-terminal-pane">
            <TerminalSlot adopt tabKey={tabKey ?? ''} />
          </div>
        )}
      </div>
    </div>
  );
}

/** The session's bar in a workspace: its Debug row reads the same gutter preferences and shell as the session's tab. */
function WorkspaceSessionBar({ process, terminal, onNew, newPending }: { process: AgenticProcess } & WorkspaceBar) {
  const [traceFilters, setTraceFilters] = usePreference<TraceFilters>(PrefKey.TRACE_FILTERS);
  const [colVis, setColVis] = usePreference<ColVisibility>(PrefKey.COLUMN_VISIBILITY);
  const { shell } = useShell(terminal ? process.shell_id : null);
  const workspace = useMemo<WorkspaceBar>(() => ({ terminal, onNew, newPending }), [terminal, onNew, newPending]);
  return (
    <ProcessToolbar
      process={process}
      traceFilters={traceFilters}
      onTraceFiltersChange={setTraceFilters}
      colVis={colVis}
      onColVisChange={setColVis}
      shell={shell}
      workspace={workspace}
    />
  );
}

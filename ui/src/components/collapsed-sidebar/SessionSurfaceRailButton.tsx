import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, dataManager } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { MODE_ICONS, MODE_LABELS, MODE_TAGS } from '@src/components/view-mode/mode-vocabulary';
import {
  askSessionTransport,
  statedTransport,
  surfaceTransportGate,
  useAskedTransport,
} from '@src/components/terminal/interactive-terminal/use-process-surface';
import { runsAsViewMode, surfaceForViewMode, useViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { useVibeOnlyAgent } from '@src/hooks/use-launching-agent';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useVibeWorkspaceSession } from '@src/pages/flow-page/use-vibe-workspace-session';
import { tagAttrs } from '@src/tags/tag-attrs';
import { ViewType } from '@src/types/ViewType';
import { useCallback, useSyncExternalStore } from 'react';

/**
 * Terminal ⇄ Chat for the session on screen — one button at the foot of the rail,
 * the session's ONE switch for what it runs as, Vibe open or closed.
 * It shows what a click switches TO, greyed while the agent is working.
 *
 * On the session's own tab a click moves the tab to the other mode. In Vibe the
 * address does not change: the click asks the session to run as the other one
 * (`askSessionTransport`) and the workspace's left pane follows. A vibe-only
 * agent's session stays a chat, so it has none.
 */
export function SessionSurfaceRailButton() {
  const { navigation, currentDock } = useDockNavigation();
  const inVibe = surfaceForViewMode(useViewMode()) === 'vibe';
  const vibeSession = useVibeWorkspaceSession();
  const pointer = currentDock?.pointer;
  const ownTab = currentDock?.viewType === ViewType.SHELL && !!pointer && DockPointer.isAgenticProcessPointer(pointer);
  const processId = inVibe
    ? (vibeSession?.processId ?? null)
    : ownTab
      ? DockPointer.extractAgenticProcessId(pointer)
      : null;
  if (!processId) return null;
  return (
    <SurfaceToggle
      key={processId}
      processId={processId}
      inVibe={inVibe}
      onPick={(id, mode) => {
        const transport = inVibe ? statedTransport(mode) : null;
        if (transport) askSessionTransport(id, transport);
        else navigation.switchSessionSurface(id, mode);
      }}
    />
  );
}

function SurfaceToggle({
  processId,
  inVibe,
  onPick,
}: {
  processId: string;
  inVibe: boolean;
  onPick: (id: string, mode: ViewMode) => void;
}) {
  const { t } = useLingui();
  const surface = surfaceForViewMode(useViewMode());
  const process = AgenticProcess.getByIdFromCache(processId);
  // What the session runs as and whether it may switch now follow the process; repaint when they change.
  const snapshot = () =>
    process ? JSON.stringify([process.pty_mode, process.status, process.workerStatus]) : '';
  useSyncExternalStore(
    useCallback((cb) => (process ? dataManager.subscribe(process.typeId, cb, false) : () => {}), [process]),
    snapshot,
    snapshot,
  );
  // In Vibe the session says what it runs as — a pick still waiting (a turn, background
  // work) counts as picked, so a click takes it back.
  const asked = useAskedTransport(inVibe ? processId : null);
  const vibeOnlyAgent = useVibeOnlyAgent(processId);
  if (vibeOnlyAgent) return null;
  const current = inVibe ? surfaceForViewMode(runsAsViewMode(asked, process?.isHeadless ?? true)) : surface;
  const next = current === 'terminal' ? ViewMode.Standard : ViewMode.Advanced;
  const Icon = MODE_ICONS[next];
  const label = MODE_LABELS[next];
  const gated = !!process && surfaceTransportGate(process, next).blocked;
  return (
    <Tooltip delayDuration={300}>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="h-9 w-9"
          aria-label={t`Switch to ${label}`}
          aria-disabled={gated || undefined}
          data-testid="session-surface-rail-button"
          {...tagAttrs(MODE_TAGS[next], 'button')}
          onClick={() => {
            if (!gated) onPick(processId, next);
          }}
        >
          <Icon className={`h-5 w-5 ${gated ? 'opacity-40' : ''}`} />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="right">
        {gated ? t`${label} — not while the agent is working` : t`Switch to ${label}`}
      </TooltipContent>
    </Tooltip>
  );
}

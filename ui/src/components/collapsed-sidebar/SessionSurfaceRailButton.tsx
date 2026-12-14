import { useLingui } from '@lingui/react/macro';
import { AgenticProcess } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { MODE_ICONS, MODE_LABELS, MODE_TAGS } from '@src/components/view-mode/mode-vocabulary';
import { surfaceTransportGate } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { surfaceForViewMode, useViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { tagAttrs } from '@src/tags/tag-attrs';
import { ViewType } from '@src/types/ViewType';

/**
 * Terminal ⇄ Chat for the session on screen — one button at the foot of the rail.
 * It shows what a click switches TO, greyed while the agent is working.
 * Only on a session's own tab; Vibe keeps its in-workspace switch.
 */
export function SessionSurfaceRailButton() {
  const { navigation, currentDock } = useDockNavigation();
  const pointer = currentDock?.pointer;
  if (currentDock?.viewType !== ViewType.SHELL || !pointer || !DockPointer.isAgenticProcessPointer(pointer))
    return null;
  return (
    <SurfaceToggle
      processId={DockPointer.extractAgenticProcessId(pointer)}
      onPick={(id, mode) => navigation.switchSessionSurface(id, mode)}
    />
  );
}

function SurfaceToggle({ processId, onPick }: { processId: string; onPick: (id: string, mode: ViewMode) => void }) {
  const { t } = useLingui();
  const surface = surfaceForViewMode(useViewMode());
  if (surface === 'vibe') return null;
  const next = surface === 'terminal' ? ViewMode.Standard : ViewMode.Advanced;
  const Icon = MODE_ICONS[next];
  const label = MODE_LABELS[next];
  const process = AgenticProcess.getByIdFromCache(processId);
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

import type { AgenticProcess } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { MODE_ICONS, MODE_LABELS, MODE_TAGS } from '@src/components/view-mode/mode-vocabulary';
import { VibeSwitch } from '@src/components/view-mode/VibeSwitch';
import { tagAttrs } from '@src/tags/tag-attrs';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import {
  SEGMENTED_ACTIVE,
  SEGMENTED_BUTTON,
  SEGMENTED_DISABLED,
  SEGMENTED_GROUP,
  SEGMENTED_IDLE,
} from '@src/components/ui/segmented';
import { runsAsViewMode, surfaceForViewMode, useViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { askSessionTransport, statedTransport, surfaceTransportGate, useAskedTransport } from './use-process-surface';

const RUNS_AS = [ViewMode.Advanced, ViewMode.Standard] as const;

/**
 * The session's switch, in two parts, styled as the footer's mode selector
 * (`SEGMENTED_*`) and speaking its vocabulary (labels, icons, tags):
 *
 *  - **Terminal | Chat** — what the session RUNS AS, drawn in Vibe only (on the
 *    session's own tab it is the rail's SessionSurfaceRailButton). Inside a
 *    workspace it is the session's transport,
 *    and picking one is a request to the session (`askSessionTransport`): the
 *    address does not change, the left pane does. A pick whose transport cannot
 *    change now (mid-turn) is greyed and inert, the reason in its tooltip
 *    (`surfaceTransportGate`).
 *  - **Vibe** — the workspace LAYOUT, in or out (`VibeSwitch`, the one control
 *    every tab enters and leaves Vibe with). It never changes what the session
 *    runs as: in opens the workspace around it, out goes to the tab of whichever
 *    of Terminal | Chat is lit.
 *
 * `workspace`: this switch is drawn by a workspace (its strip), as opposed to
 * the session's own tab.
 */
export function SessionSurfaceSwitch({ process, workspace = false }: { process: AgenticProcess; workspace?: boolean }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const surface = surfaceForViewMode(useViewMode());
  const vibe = workspace || surface === 'vibe';
  // In Vibe the session says what it runs as — a pick still waiting (a turn, background
  // work) is lit as picked, so picking the other one takes it back.
  const asked = useAskedTransport(workspace ? process.id : null);
  const runsAs = surfaceForViewMode(runsAsViewMode(asked, process.isHeadless));

  const pick = (mode: ViewMode) => {
    const transport = statedTransport(mode);
    if (workspace && transport) askSessionTransport(process.id, transport);
    else navigation.switchSessionSurface(process.id, mode);
  };

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex items-center gap-1" data-testid="session-surface-switch">
        {vibe && (
          <div role="radiogroup" aria-label={t`Run this session as`} className={SEGMENTED_GROUP}>
            {RUNS_AS.map((mode) => {
              const segment = surfaceForViewMode(mode);
              const Icon = MODE_ICONS[mode];
              const label = MODE_LABELS[mode];
              const active = segment === runsAs;
              const gated = !active && surfaceTransportGate(process, mode).blocked;
              return (
                <Tooltip key={segment}>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      role="radio"
                      aria-checked={active}
                      aria-disabled={gated || undefined}
                      aria-label={label}
                      data-testid={`session-surface-${segment}`}
                      {...tagAttrs(MODE_TAGS[mode], 'button')}
                      onClick={() => {
                        if (!active && !gated) pick(mode);
                      }}
                      className={`${SEGMENTED_BUTTON} ${gated ? SEGMENTED_DISABLED : active ? SEGMENTED_ACTIVE : SEGMENTED_IDLE}`}
                    >
                      <Icon className="h-3 w-3" />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent>{gated ? t`${label} — not while the agent is working` : label}</TooltipContent>
                </Tooltip>
              );
            })}
          </div>
        )}
        <VibeSwitch target={{ processId: process.id }} workspace={workspace} />
      </div>
    </TooltipProvider>
  );
}

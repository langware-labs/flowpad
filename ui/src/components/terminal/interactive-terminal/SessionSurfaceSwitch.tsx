import { WorkerMode, type AgenticProcess } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { MODE_ICONS, MODE_LABELS, MODE_TAGS } from '@src/components/view-mode/mode-vocabulary';
import { tagAttrs } from '@src/tags/tag-attrs';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import {
  SEGMENTED_ACTIVE,
  SEGMENTED_BUTTON,
  SEGMENTED_DISABLED,
  SEGMENTED_GROUP,
  SEGMENTED_IDLE,
} from '@src/components/ui/segmented';
import { surfaceForViewMode, useViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { askSessionTransport, statedTransport, surfaceTransportGate, useAskedTransport } from './use-process-surface';

const RUNS_AS = [ViewMode.Advanced, ViewMode.Standard] as const;

/**
 * The session's switch, in two parts, styled as the footer's mode selector
 * (`SEGMENTED_*`) and speaking its vocabulary (labels, icons, tags):
 *
 *  - **Terminal | Chat** — what the session RUNS AS, in any layout. On the
 *    session's own tab it is the tab's mode, and picking one re-points the tab
 *    (`switchSessionSurface`). Inside a workspace it is the session's transport,
 *    and picking one is a request to the session (`askSessionTransport`): the
 *    address does not change, the left pane does. A pick whose transport cannot
 *    change now (mid-turn) is greyed and inert, the reason in its tooltip
 *    (`surfaceTransportGate`).
 *  - **Vibe** — the workspace LAYOUT, on or off. It never changes what the
 *    session runs as: on opens the workspace around it, off goes to the tab of
 *    whichever of Terminal | Chat is lit.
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
  const onPty = asked ? asked === WorkerMode.Interactive : !process.isHeadless;
  const runsAsMode = onPty ? ViewMode.Advanced : ViewMode.Standard;
  const runsAs = vibe ? surfaceForViewMode(runsAsMode) : surface;
  const VibeIcon = MODE_ICONS[ViewMode.Vibe];
  const vibeLabel = MODE_LABELS[ViewMode.Vibe];

  const pick = (mode: ViewMode) => {
    const transport = statedTransport(mode);
    if (workspace && transport) askSessionTransport(process.id, transport);
    else navigation.switchSessionSurface(process.id, mode);
  };
  const toggleVibe = () =>
    navigation.switchSessionSurface(process.id, vibe ? runsAsMode : ViewMode.Vibe);

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex items-center gap-1" data-testid="session-surface-switch">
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
        <div className={SEGMENTED_GROUP}>
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-pressed={vibe}
                aria-label={vibeLabel}
                data-testid="session-surface-vibe"
                {...tagAttrs(MODE_TAGS[ViewMode.Vibe], 'button')}
                onClick={toggleVibe}
                className={`${SEGMENTED_BUTTON} ${vibe ? SEGMENTED_ACTIVE : SEGMENTED_IDLE}`}
              >
                <VibeIcon className="h-3 w-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent>{vibeLabel}</TooltipContent>
          </Tooltip>
        </div>
      </div>
    </TooltipProvider>
  );
}

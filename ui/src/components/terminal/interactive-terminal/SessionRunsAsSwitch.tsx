import { useLingui } from '@lingui/react/macro';
import { dataManager, instancePreferences, PrefKey, type AgenticProcess } from '@sdk';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import {
  SEGMENTED_ACTIVE,
  SEGMENTED_BUTTON,
  SEGMENTED_DISABLED,
  SEGMENTED_GROUP,
  SEGMENTED_IDLE,
} from '@src/components/ui/segmented';
import { MODE_ICONS, MODE_LABELS, MODE_TAGS } from '@src/components/view-mode/mode-vocabulary';
import {
  runsAsViewMode,
  sessionIdForDock,
  surfaceForViewMode,
  useViewMode,
  ViewMode,
} from '@src/contexts/view-mode-context';
import { useVibeOnlyAgent } from '@src/hooks/use-launching-agent';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useVibeWorkspaceSession } from '@src/pages/flow-page/use-vibe-workspace-session';
import { tagAttrs } from '@src/tags/tag-attrs';
import { useCallback, useSyncExternalStore } from 'react';
import { askSessionTransport, statedTransport, surfaceTransportGate, useAskedTransport } from './use-process-surface';

const RUNS_AS = [ViewMode.Standard, ViewMode.Advanced] as const;

/**
 * Chat | Terminal — the session's ONE switch for what it runs as: two joined
 * segments, the lit one is the current mode. It sits in the bottom ribbon beside
 * the quick prompts note, and in the composer of Vibe's chat (which has no ribbon).
 *
 * On the session's own tab a pick moves the tab to the other mode. In Vibe the
 * address does not change: the pick asks the session to run as the other one
 * (`askSessionTransport`) and the workspace's left pane follows. A pick is also
 * remembered as the mode the next new chat opens in (`newSessionViewMode`).
 *
 * Drawn only for the session on screen (its tab, or the Vibe around it): an
 * embedded terminal has no address to move. A vibe-only agent's session stays a
 * chat, so it has none.
 */
export function SessionRunsAsSwitch({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const surface = surfaceForViewMode(useViewMode());
  const inVibe = surface === 'vibe';
  const vibeSession = useVibeWorkspaceSession();
  // What the session runs as and whether it may switch now follow the process; repaint when they change.
  const snapshot = () => JSON.stringify([process.pty_mode, process.status, process.workerStatus]);
  useSyncExternalStore(
    useCallback((cb) => dataManager.subscribe(process.typeId, cb, false), [process]),
    snapshot,
    snapshot,
  );
  // In Vibe the session says what it runs as — a pick still waiting (a turn, background
  // work) counts as picked, so picking the other one takes it back.
  const asked = useAskedTransport(inVibe ? process.id : null);
  const vibeOnlyAgent = useVibeOnlyAgent(process.id);

  const onScreen = inVibe ? vibeSession?.processId : currentDock && sessionIdForDock(currentDock);
  if (onScreen !== process.id || vibeOnlyAgent) return null;

  const current = inVibe ? surfaceForViewMode(runsAsViewMode(asked, process.isHeadless)) : surface;

  const pick = (mode: ViewMode) => {
    instancePreferences.set(PrefKey.NEW_SESSION_MODE, mode);
    const transport = inVibe ? statedTransport(mode) : null;
    if (transport) askSessionTransport(process.id, transport);
    else navigation.switchSessionSurface(process.id, mode);
  };

  return (
    <TooltipProvider delayDuration={300}>
      <div
        role="radiogroup"
        aria-label={t`Run this session as`}
        className={SEGMENTED_GROUP}
        data-testid="session-runs-as-switch"
      >
        {RUNS_AS.map((mode) => {
          const segment = surfaceForViewMode(mode);
          const Icon = MODE_ICONS[mode];
          const label = MODE_LABELS[mode];
          const active = segment === current;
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
                  <Icon className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent side="top">{gated ? t`${label} — not while the agent is working` : label}</TooltipContent>
            </Tooltip>
          );
        })}
      </div>
    </TooltipProvider>
  );
}

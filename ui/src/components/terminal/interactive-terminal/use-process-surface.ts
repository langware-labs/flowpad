import { t } from '@lingui/core/macro';
import { useEffect, useSyncExternalStore } from 'react';
import { isWorking, WorkerMode, type AgenticProcess } from '@sdk';
// By path, not through the `@sdk` barrel: the decision is the SDK's, and a test
// that replaces the barrel still runs the real one.
import {
  forgetTransportAsk,
  observeTransport,
  releaseTransport,
  subscribeTransportWaits,
  transportAsked,
  transportSwitching,
  transportWait,
  type TransportHost,
} from '@sdk/process/transport/transport-controller';
import { transportGate, type TransportGate, type TransportWait } from '@sdk/process/transport/transport-machine';
import { useEntity } from '@src/hooks/entity-hooks';
import { useViewMode, viewModePtyMode, ViewMode } from '@src/contexts/view-mode-context';
import { notify } from '@src/notifications/notify';

export {
  BACKGROUND_TASKS_RUNNING,
  /** Pick Chat or Terminal for the session of the workspace on screen — a request, not a navigation. */
  askTransport as askSessionTransport,
  /** Test seam: forget what each process was reconciled to. */
  resetTransportState as resetSurfaceReconcileState,
} from '@sdk/process/transport/transport-controller';

interface UseProcessSurfaceOptions {
  process?: AgenticProcess | null;
  /** Whether a lifecycle mutation may start now. The session's terminal panel
   *  keeps this false while its own `/open` is in flight: a mode change made
   *  meanwhile stays unanswered, then is acted on when startup is ready. */
  canSwitch?: boolean;
  /** Subscribe to the process inside this hook. Disable this when the owning
   *  component already received `process` from `useEntity`: the same object is
   *  then both the reactive render source and the lifecycle mutation target. */
  subscribeToProcess?: boolean;
  /** What the screen states when it is a WORKSPACE: none (`null`) — it shows the
   *  session on whichever transport it is on — except for a vibe-only agent's
   *  session, which is a chat. Unset on a tab, whose view mode states it. */
  workspace?: WorkerMode | null;
}

/** The request key of a workspace: one screen, whichever of its tabs is open. */
const WORKSPACE_KEY = 'workspace';

/** Why a process's transport switch is waiting — see `TransportWait`. */
export type SurfaceSwitchWait = TransportWait;
export type SurfaceTransportGate = TransportGate;
/** The backend action a transport change lands on. */
export type TransportRoute = NonNullable<TransportGate['route']>;

const transportOf = (ptyMode: boolean): WorkerMode => (ptyMode ? WorkerMode.Interactive : WorkerMode.CLI);

/** Why this process's transport switch is held back right now, or null. */
export function useSurfaceSwitchWait(processId: string | null | undefined): SurfaceSwitchWait | null {
  return useSyncExternalStore(subscribeTransportWaits, () => transportWait(processId));
}

/** The transport this session is being switched to right now (the request is out), or null. */
export function useTransportSwitching(processId: string | null | undefined): WorkerMode | null {
  return useSyncExternalStore(subscribeTransportWaits, () => transportSwitching(processId));
}

/** The transport picked for this session inside a workspace and not answered yet, or null. */
export function useAskedTransport(processId: string | null | undefined): WorkerMode | null {
  return useSyncExternalStore(subscribeTransportWaits, () => transportAsked(processId));
}

/**
 * What selecting `viewMode` would do to a session's transport, and whether the
 * server would accept it right now — the one predicate the session's
 * `SessionSurfaceSwitch` greys its segments on (`transportGate`). Keyed on a turn
 * in flight, NOT readiness: a FAILED session and an `/exit`-ed PTY are not ready
 * but need the click. Vibe is a layout: it states no transport, so selecting it
 * never switches and is never refused.
 */
export function surfaceTransportGate(
  process: AgenticProcess | null | undefined,
  viewMode: ViewMode,
): SurfaceTransportGate {
  const actual = transportOf(!(process?.isHeadless ?? false));
  const wanted = statedTransport(viewMode) ?? actual;
  // No session: asking for the transport it is "on" is the machine's no-switch answer.
  if (!process) return transportGate(wanted, false, wanted);
  return transportGate(actual, isWorking(process.status), wanted);
}

/** The transport a view mode states: the terminal modes a PTY, Chat the headless one, Vibe none. */
export function statedTransport(viewMode: ViewMode): WorkerMode | null {
  return viewMode === ViewMode.Vibe ? null : transportOf(viewModePtyMode(viewMode));
}

/**
 * Keep one process's TRANSPORT aligned with what is on screen: a Terminal tab
 * requires a PTY, a Chat tab the headless one; Vibe and every workspace state
 * none, and show the session on whichever it is on.
 *
 * This hook only REPORTS — which mode the screen is in, and what the session is
 * on. Whether that means a switch, a wait or nothing is decided by the SDK
 * (`ts_sdk/src/process/transport/`), which also keeps the per-session state, so
 * it survives the component swap a mode change causes. Mount it wherever a
 * session is on screen; `InteractiveTerminal` reads {@link useSurfaceSwitchWait}
 * to keep the terminal up while a switch waits.
 *
 * By default it returns the reactive entity it subscribes to; an existing
 * `useEntity` owner can disable that subscription and receive its own process
 * back unchanged.
 */
export function useProcessSurface({
  process,
  canSwitch = true,
  subscribeToProcess = true,
  workspace,
}: UseProcessSurfaceOptions): AgenticProcess | null {
  // The tab's stated mode (or the app's one mode) — never the stored preference,
  // so it is known at once and there is no late-resolving value to wait out.
  const viewMode = useViewMode();
  const { data: liveProcess } = useEntity<AgenticProcess>(process?.typeId ?? null, {
    enabled: subscribeToProcess,
  });
  const live = liveProcess ?? process ?? null;
  const ptyMode = !(live?.isHeadless ?? false);
  const turnInFlight = isWorking(live?.status);
  // Not part of the report, but each is a moment an unanswered request is worth
  // asking again: a short turn can start and end inside one render, and a chat
  // worker parked on background work is not "working", so the end of that work
  // flips nothing else.
  const transcriptEntry = live?.worker_status_detail_id ?? null;
  const backgroundWork = !!live?.background_work;
  const inWorkspace = workspace !== undefined;
  const mode = inWorkspace ? workspace : statedTransport(viewMode);
  const key = inWorkspace ? WORKSPACE_KEY : viewMode;

  // A pick made in a workspace belongs to that visit: it is not carried to the
  // session's next one. Keyed on the session alone — the effect below re-runs
  // (and releases) on every report.
  const shownId = live?.id ?? null;
  useEffect(() => {
    if (shownId) return () => forgetTransportAsk(shownId);
  }, [shownId]);

  useEffect(() => {
    if (!live) return;
    const processId = live.id;
    const host: TransportHost = {
      switchMode: (mode) => live.switchMode(mode),
      loadHistory: (options) => live.loadHistory(options),
      onFailure: (mode, error) => {
        console.error('[sessionSurface] mode switch failed', error);
        notify.error({
          title: mode === WorkerMode.Interactive ? t`Could not switch to terminal` : t`Could not switch to chat`,
          message: error instanceof Error ? error.message : String(error),
        });
      },
    };
    observeTransport(
      processId,
      { mode, key, actual: transportOf(ptyMode), working: turnInFlight, held: !canSwitch },
      host,
    );
    return () => releaseTransport(processId);
  }, [mode, key, live, ptyMode, turnInFlight, transcriptEntry, backgroundWork, canSwitch]);

  return live;
}

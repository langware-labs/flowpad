import type { WorkerMode } from '../agentic-types';
import {
  INITIAL_TRANSPORT_STATE,
  step,
  withAsk,
  type TransportAsk,
  type TransportEffect,
  type TransportEvent,
  type TransportInput,
  type TransportState,
  type TransportWait,
} from './transport-machine';

/**
 * Runs the transport machine for every session this client shows: one state per
 * process id, kept here rather than in a component, because the component that
 * shows a session is replaced whenever its layout changes — the state has to
 * outlive it.
 */

/** What the controller needs from a session to act on a decision. */
export interface TransportHost {
  switchMode(mode: WorkerMode): Promise<void>;
  loadHistory(options: { force: true }): Promise<void>;
  /** A switch failed for a reason other than background work still running. */
  onFailure(mode: WorkerMode, error: unknown): void;
}

/** The server's `switch-mode` 409 message while background work still runs
 *  (`BACKGROUND_TASKS_RUNNING` in `agentic_process.py`). */
export const BACKGROUND_TASKS_RUNNING = 'background tasks are running';

const states = new Map<string, TransportState>();
const hosts = new Map<string, TransportHost>();
/** What each session's screen last reported, before a pick is folded in. */
const screens = new Map<string, TransportInput>();
/** The latest pick for a session whose screen states no transport (`askTransport`).
 *  Kept once answered, while that screen shows the session: the pick is the request
 *  the screen stands on, so it is not answered a second time. */
const asks = new Map<string, TransportAsk>();
let askCount = 0;
const waitListeners = new Set<() => void>();
const changed = () => waitListeners.forEach((listener) => listener());

/** The server's reason for refusing a switch: an HTTP refusal carries it in the
 *  envelope (`response.data.message`), a WebSocket one as the Error's message. */
function refusalMessage(error: unknown): string {
  const envelope = (error as { response?: { data?: { message?: unknown } } } | null)?.response?.data;
  if (typeof envelope?.message === 'string') return envelope.message;
  return error instanceof Error ? error.message : String(error);
}

function dispatch(processId: string, event: TransportEvent, issuer?: TransportHost): void {
  const before = states.get(processId) ?? INITIAL_TRANSPORT_STATE;
  const { state, effects } = step(before, event);
  states.set(processId, state);
  if (
    state.wait !== before.wait ||
    state.inFlight?.mode !== before.inFlight?.mode ||
    state.settledKey !== before.settledKey
  ) {
    changed();
  }
  const host = hosts.get(processId) ?? issuer;
  if (host) effects.forEach((effect) => run(processId, effect, host));
}

/** Send the machine what the session's screen asks, with its latest pick folded in. */
function report(processId: string): void {
  const screen = screens.get(processId);
  if (screen) dispatch(processId, { type: 'input', input: withAsk(screen, asks.get(processId)) });
}

function run(processId: string, effect: TransportEffect, host: TransportHost): void {
  if (effect.type === 'reload_history') {
    // The transcript reload is slow on a large session and only repaints the
    // chat, so nothing waits for it.
    void host
      .loadHistory({ force: true })
      .catch((error) => console.debug('[transport] transcript reload deferred:', error));
    return;
  }
  const requestKey = states.get(processId)?.inFlight?.key;
  host.switchMode(effect.mode).then(
    () => dispatch(processId, { type: 'switched' }, host),
    (error) => {
      if (refusalMessage(error).includes(BACKGROUND_TASKS_RUNNING)) {
        dispatch(processId, { type: 'refused_background' });
        return;
      }
      dispatch(processId, { type: 'failed' });
      // A failed pick is over (the screen's own request is retried on a later
      // input; a pick is made again by the person who made it).
      if (asks.get(processId)?.key === requestKey) forgetTransportAsk(processId);
      host.onFailure(effect.mode, error);
    },
  );
}

/** Report what the screen asks of a session and what the session is on. */
export function observeTransport(processId: string, input: TransportInput, host: TransportHost): void {
  hosts.set(processId, host);
  screens.set(processId, input);
  // A screen that states a transport overrides a pick made where none was stated.
  if (input.mode !== null) forgetTransportAsk(processId);
  report(processId);
}

/** Nothing shows the session any more: a switch that lands now is not followed by another. */
export function releaseTransport(processId: string): void {
  hosts.delete(processId);
  screens.delete(processId);
  dispatch(processId, { type: 'release' });
}

/**
 * The person picked a transport for a session whose screen states none (Chat or
 * Terminal inside a workspace). ONE request, answered by the machine like any
 * other: it waits out a turn or background work, and is answered once. It is
 * dropped when its switch fails, when a screen states a transport, or when the
 * session leaves the screen (`forgetTransportAsk`); a newer pick replaces it, so
 * picking the transport the session is on cancels one still waiting. Ignored on
 * a screen that states a transport.
 */
export function askTransport(processId: string, mode: WorkerMode): void {
  if (screens.get(processId)?.mode !== null) return;
  asks.set(processId, { mode, key: `ask#${++askCount}` });
  report(processId);
  changed();
}

/** The session left the screen: a pick made there is not carried to its next visit. */
export function forgetTransportAsk(processId: string): void {
  if (asks.delete(processId)) changed();
}

/** The transport a pick still waiting asks this session for, or null. */
export function transportAsked(processId: string | null | undefined): WorkerMode | null {
  const ask = processId ? asks.get(processId) : undefined;
  return ask && states.get(processId as string)?.settledKey !== ask.key ? ask.mode : null;
}

/** Why this session's requested switch is held back right now, or null. */
export function transportWait(processId: string | null | undefined): TransportWait | null {
  return (processId && states.get(processId)?.wait) || null;
}

/**
 * The transport a switch in flight is taking this session to, or null. Until it
 * lands the session is still on the OTHER one — the entity already carries the
 * asked transport (`switchMode` stages it before the request), so a reader of
 * the entity alone would draw a transport the server may still refuse.
 */
export function transportSwitching(processId: string | null | undefined): WorkerMode | null {
  return (processId && states.get(processId)?.inFlight?.mode) || null;
}

/** Told when a session's wait, its switch in flight or its waiting pick changes. */
export function subscribeTransportWaits(listener: () => void): () => void {
  waitListeners.add(listener);
  return () => waitListeners.delete(listener);
}

/** Test seam: forget every session's transport state. */
export function resetTransportState(): void {
  states.clear();
  hosts.clear();
  screens.clear();
  asks.clear();
}

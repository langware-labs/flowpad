import type { WorkerMode } from '../agentic-types';
import {
  INITIAL_TRANSPORT_STATE,
  step,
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
const waitListeners = new Set<() => void>();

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
  if (state.wait !== before.wait) waitListeners.forEach((listener) => listener());
  const host = hosts.get(processId) ?? issuer;
  if (host) effects.forEach((effect) => run(processId, effect, host));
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
  host.switchMode(effect.mode).then(
    () => dispatch(processId, { type: 'switched' }, host),
    (error) => {
      if (refusalMessage(error).includes(BACKGROUND_TASKS_RUNNING)) {
        dispatch(processId, { type: 'refused_background' });
        return;
      }
      dispatch(processId, { type: 'failed' });
      host.onFailure(effect.mode, error);
    },
  );
}

/** Report what the screen asks of a session and what the session is on. */
export function observeTransport(processId: string, input: TransportInput, host: TransportHost): void {
  hosts.set(processId, host);
  dispatch(processId, { type: 'input', input });
}

/**
 * `host` stopped showing the session: a switch that lands now is not followed by
 * another. A no-op when a newer observer already took over (a layout change
 * mounts the next one before the previous one lets go).
 */
export function releaseTransport(processId: string, host: TransportHost): void {
  if (hosts.get(processId) !== host) return;
  hosts.delete(processId);
  dispatch(processId, { type: 'release' });
}

/** Why this session's requested switch is held back right now, or null. */
export function transportWait(processId: string | null | undefined): TransportWait | null {
  return (processId && states.get(processId)?.wait) || null;
}

export function subscribeTransportWaits(listener: () => void): () => void {
  waitListeners.add(listener);
  return () => waitListeners.delete(listener);
}

/** Test seam: forget every session's transport state. */
export function resetTransportState(): void {
  states.clear();
  hosts.clear();
}

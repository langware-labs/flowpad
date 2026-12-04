import { WorkerMode } from '../agentic-types';

/**
 * The transport decision of ONE agent session — pure: no React, no entity, no
 * view mode. `step` answers "given what the screen asks for and what the session
 * is on, what happens now"; `transport-controller.ts` runs the answer.
 *
 * A session has two mutually exclusive transports (`WorkerMode`): a live PTY, or
 * the headless chat. The screen asks for one; the rules for following it:
 *
 *  - Asking for the transport the session is already on never starts or kills a
 *    worker — opening a session is not a switch.
 *  - A request is answered ONCE per `key` (what is on screen). When something
 *    else moves the transport later, it is not repeated: two windows showing one
 *    session must not switch it back and forth.
 *  - No switch while a turn is in flight: the server refuses it (409), and a
 *    worker started beside a running turn would write the same transcript
 *    (FLOWPAD-2130). The request stays unanswered and is retried on a later input.
 *  - One switch at a time. An input that arrives during a switch is kept and
 *    evaluated when the switch lands.
 *  - Background work still running in the worker is a wait, not a failure
 *    (FLOWPAD-2240). A failed switch is retried on a later input, never by itself.
 *  - Landing on the chat reloads the transcript — turns typed into the terminal
 *    never reached this client (FLOWPAD-2013) — and only once no turn is running,
 *    because a forced reload replaces rows that are not on disk yet.
 */

export interface TransportInput {
  /** The transport the screen asks for. */
  mode: WorkerMode;
  /** What is on screen, as an opaque token: a request is answered once per key. */
  key: string;
  /** The transport the session is on. */
  actual: WorkerMode;
  /** A turn is in flight — the server would refuse a switch. */
  working: boolean;
  /** The owning panel is still starting the session: no switch until it is done. */
  held: boolean;
}

/** Why a requested switch has not happened yet — what the screen may say. */
export type TransportWait = 'busy' | 'background' | 'switching';

export interface TransportState {
  /** The latest input, or null while nothing shows the session. */
  input: TransportInput | null;
  /** The key last answered; undefined until the session was first seen. */
  settledKey: string | undefined;
  /** The one switch running now. */
  inFlight: { mode: WorkerMode; key: string } | null;
  wait: TransportWait | null;
}

export type TransportEvent =
  | { type: 'input'; input: TransportInput }
  /** Nothing shows the session any more. */
  | { type: 'release' }
  | { type: 'switched' }
  | { type: 'refused_background' }
  | { type: 'failed' };

export type TransportEffect = { type: 'switch'; mode: WorkerMode } | { type: 'reload_history' };

interface TransportStep {
  state: TransportState;
  effects: TransportEffect[];
}

export const INITIAL_TRANSPORT_STATE: TransportState = {
  input: null,
  settledKey: undefined,
  inFlight: null,
  wait: null,
};

export function step(state: TransportState, event: TransportEvent): TransportStep {
  switch (event.type) {
    case 'input':
      return evaluate({ ...state, input: event.input });
    case 'release':
      return { state: { ...state, input: null }, effects: [] };
    case 'switched': {
      const done = state.inFlight;
      if (!done) return { state, effects: [] };
      const landed = evaluate({
        input: state.input && { ...state.input, actual: done.mode },
        settledKey: done.key,
        inFlight: null,
        wait: null,
      });
      return { state: landed.state, effects: [{ type: 'reload_history' }, ...landed.effects] };
    }
    case 'refused_background':
      return { state: { ...state, inFlight: null, wait: 'background' }, effects: [] };
    case 'failed':
      return { state: { ...state, inFlight: null, wait: null }, effects: [] };
  }
}

function evaluate(state: TransportState): TransportStep {
  const input = state.input;
  if (!input || state.inFlight) return { state, effects: [] };
  const matches = input.mode === input.actual;
  // First sight of a session already on the asked transport: nothing to do.
  if (state.settledKey === undefined && matches) return { state: { ...state, settledKey: input.key }, effects: [] };
  if (state.settledKey === input.key) return { state, effects: [] };

  if (matches) {
    if (input.mode === WorkerMode.Interactive)
      return { state: { ...state, settledKey: input.key, wait: null }, effects: [] };
    // Left unanswered while a turn runs, so the reload happens when it ends.
    if (input.working) return { state: { ...state, wait: null }, effects: [] };
    return { state: { ...state, settledKey: input.key, wait: null }, effects: [{ type: 'reload_history' }] };
  }
  if (input.held) return { state, effects: [] };
  if (input.working) return { state: { ...state, wait: 'busy' }, effects: [] };
  return {
    state: {
      ...state,
      inFlight: { mode: input.mode, key: input.key },
      // Leaving the terminal: say so until the server answers, instead of a chat
      // drawn over a PTY the server may still refuse to end.
      wait: input.mode === WorkerMode.CLI ? 'switching' : state.wait,
    },
    effects: [{ type: 'switch', mode: input.mode }],
  };
}

/** What asking for `mode` would do to a session's transport, and whether the server would take it now. */
export interface TransportGate {
  /** The mode implies a transport change (a worker spawn or a PTY kill). */
  needsSwitch: boolean;
  /** The backend action that change is issued against, or null for none. */
  route: 'switch-mode' | null;
  /** …and that route refuses it right now. */
  blocked: boolean;
}

/**
 * ONE predicate for "can this session change transport now", shared by the
 * machine's own guard and the session's surface switch, mirroring the one server
 * answer: `switch-mode` refuses while a turn is in flight, in both directions.
 */
export function transportGate(actual: WorkerMode, working: boolean, mode: WorkerMode): TransportGate {
  if (actual === mode) return { needsSwitch: false, route: null, blocked: false };
  return { needsSwitch: true, route: 'switch-mode', blocked: working };
}

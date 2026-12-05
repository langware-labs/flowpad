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
 *  - A screen that shows the session on whichever transport it is on (a
 *    workspace) states NONE (`mode: null`): it wants what the session has. A pick
 *    made there is a request under its own key (`withAsk`), so it is answered
 *    once and every rule below applies to it unchanged. The screen stands on
 *    that request from then on: an answered pick is not answered again.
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
  /** The transport the screen asks for; null when it shows whichever the session is on. */
  mode: WorkerMode | null;
  /** What is on screen, as an opaque token: a request is answered once per key. */
  key: string;
  /** The transport the session is on. */
  actual: WorkerMode;
  /** A turn is in flight — the server would refuse a switch. */
  working: boolean;
  /** The owning panel is still starting the session: no switch until it is done. */
  held: boolean;
}

/** A pick made on a screen that states no transport (Chat / Terminal inside a workspace). */
export interface TransportAsk {
  mode: WorkerMode;
  /** The pick's own request key: each pick is answered once, apart from the screen's. */
  key: string;
}

/**
 * What the screen asks once its latest pick is folded in: the pick's transport,
 * under the pick's key. A screen that states a transport is not overridden.
 */
export function withAsk(input: TransportInput, ask: TransportAsk | null | undefined): TransportInput {
  if (!ask || input.mode !== null) return input;
  return { ...input, mode: ask.mode, key: ask.key };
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
      // Landing reloads the transcript once, whatever the screen now stands on.
      const then = landed.effects.filter((effect) => effect.type !== 'reload_history');
      return { state: landed.state, effects: [{ type: 'reload_history' }, ...then] };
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
  // A screen that states no transport wants the one the session has.
  const wanted = input.mode ?? input.actual;
  const matches = wanted === input.actual;
  // First sight of a session already on the asked transport: nothing to do.
  if (state.settledKey === undefined && matches) return { state: { ...state, settledKey: input.key }, effects: [] };
  // Answered already — and a wait left by a request the screen has since dropped is over.
  if (state.settledKey === input.key) return { state: state.wait ? { ...state, wait: null } : state, effects: [] };

  if (matches) {
    if (wanted === WorkerMode.Interactive)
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
      inFlight: { mode: wanted, key: input.key },
      // Leaving the terminal: say so until the server answers, instead of a chat
      // drawn over a PTY the server may still refuse to end.
      wait: wanted === WorkerMode.CLI ? 'switching' : state.wait,
    },
    effects: [{ type: 'switch', mode: wanted }],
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

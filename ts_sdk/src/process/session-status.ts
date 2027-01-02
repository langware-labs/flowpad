/**
 * The one session status — TS mirror of `flow_sdk/builtin/agentic_process/session_status.py`.
 *
 * A dot path whose first segment is the family; the rest picks the action:
 *
 *     starting · working · waiting.question · waiting.plan · waiting.permission
 *     ready · ready.done · ready.goal · ready.interrupted · ready.background
 *     ready.interrupted.<cause>   what cut the turn: user · app_closed · process_closed
 *     error.turn.<reason>   the last turn failed; the worker is fine (re-prompt)
 *     error.<launch code>   the session is down (fix, then restart)
 *     error.crashed
 *     closing · closed
 *
 * The backend saves it and moves it; the frontend only reads it. "A turn is in flight" is
 * `isWorking`. The worker's raw state (`WorkerStatus`) is a diagnostic. Truth table:
 * `test_fixtures/session_status_cases.json`, read by the Python and the TS tests alike.
 */

export const SessionStatus = {
  STARTING: 'starting',
  WORKING: 'working',
  WAITING_QUESTION: 'waiting.question',
  WAITING_PLAN: 'waiting.plan',
  WAITING_PERMISSION: 'waiting.permission',
  READY: 'ready',
  READY_DONE: 'ready.done',
  READY_GOAL: 'ready.goal',
  READY_INTERRUPTED: 'ready.interrupted',
  READY_BACKGROUND: 'ready.background',
  ERROR_CRASHED: 'error.crashed',
  CLOSING: 'closing',
  CLOSED: 'closed',
} as const;

export type SessionStatusFamily = 'starting' | 'working' | 'waiting' | 'ready' | 'error' | 'closing' | 'closed';

/** Anything that carries a saved session status. */
export interface StatusCarrier {
  status?: string | null;
  dismissed?: boolean | null;
  pty_mode?: boolean | null;
  ptyMode?: boolean | null;
  visible?: boolean | null;
  session_id?: string | null;
  resting?: boolean | null;
}

const ERROR_TURN = 'error.turn';
/** "Requiring your action" — only what the person must act on. `ready.background` (the session's own
 *  work still runs) stays out; see `_UNREVIEWED` in session_status.py. */
const UNREVIEWED = new Set<string>([SessionStatus.READY_DONE, SessionStatus.READY_GOAL]);

function statusOf(s: StatusCarrier | string | null | undefined): string {
  return (typeof s === 'string' ? s : s?.status) || SessionStatus.CLOSED;
}

function ptyOf(s: StatusCarrier): boolean {
  return s.pty_mode ?? s.ptyMode ?? s.visible ?? false;
}

export function statusFamily(s: StatusCarrier | string | null | undefined): SessionStatusFamily {
  return statusOf(s).split('.', 1)[0] as SessionStatusFamily;
}

/** What *table* says of a status, or of the closest status above it: `error.turn.limit`, `error.turn`, `error`. */
export function forStatus<T>(table: Record<string, T>, status: string): T | undefined {
  for (let key = status; key; key = key.slice(0, Math.max(0, key.lastIndexOf('.')))) {
    if (table[key] !== undefined) return table[key];
  }
  return undefined;
}

/** The last turn failed and the worker is still usable. */
export function isTurnError(s: StatusCarrier | string | null | undefined): boolean {
  const status = statusOf(s);
  return status === ERROR_TURN || status.startsWith(`${ERROR_TURN}.`);
}

/** The last turn was cut before it finished, whatever cut it. */
export function isInterrupted(s: StatusCarrier | string | null | undefined): boolean {
  const status = statusOf(s);
  return status === SessionStatus.READY_INTERRUPTED || status.startsWith(`${SessionStatus.READY_INTERRUPTED}.`);
}

/** The session itself is down: a launch failure or a crash. */
export function isSessionError(s: StatusCarrier | string | null | undefined): boolean {
  return statusFamily(s) === 'error' && !isTurnError(s);
}

/** A turn is in flight — the one meaning of "busy". */
export function isWorking(s: StatusCarrier | string | null | undefined): boolean {
  return statusOf(s) === SessionStatus.WORKING;
}

/** The session waits for its person (before the `dismissed` flag is applied). */
export function needsYou(s: StatusCarrier | string | null | undefined): boolean {
  const fam = statusFamily(s);
  return fam === 'waiting' || fam === 'error' || UNREVIEWED.has(statusOf(s)) || isInterrupted(s);
}

/** No worker is left and none is coming: closed, or the session itself failed. */
export function isEnded(s: StatusCarrier | string | null | undefined): boolean {
  return statusOf(s) === SessionStatus.CLOSED || isSessionError(s);
}

/** A terminal (PTY) session's worker is alive. A chat session keeps none between turns. */
export function workerUp(s: StatusCarrier | string | null | undefined): boolean {
  const fam = statusFamily(s);
  return fam === 'working' || fam === 'waiting' || fam === 'ready' || isTurnError(s);
}

/** An OS worker exists or is coming up / going down. A chat session has one only during a turn, and a resting one has given it up. */
export function hasWorker(s: StatusCarrier): boolean {
  const status = statusOf(s);
  if (status === SessionStatus.STARTING || status === SessionStatus.CLOSING) return true;
  return ptyOf(s) ? workerUp(s) && !s.resting : isWorking(s);
}

export function isStartable(s: StatusCarrier | string | null | undefined): boolean {
  return statusOf(s) === SessionStatus.CLOSED || isSessionError(s);
}

/** A new prompt can be sent now. */
export function acceptsPrompt(s: StatusCarrier): boolean {
  const fam = statusFamily(s);
  // Typed into a permission prompt, a message would answer it.
  if (statusOf(s) === SessionStatus.WAITING_PERMISSION) return false;
  if (fam === 'ready' || fam === 'waiting' || isTurnError(s)) return true;
  return statusOf(s) === SessionStatus.CLOSED && !ptyOf(s) && !!s.session_id;
}

/** The status says why the last turn or the session failed: its reason (`limit`, `signed_out`, …) or code. */
export function errorReason(s: StatusCarrier | string | null | undefined): string {
  const status = statusOf(s);
  if (isTurnError(status)) return status.slice(ERROR_TURN.length + 1);
  return statusFamily(status) === 'error' ? status.slice('error.'.length) : '';
}

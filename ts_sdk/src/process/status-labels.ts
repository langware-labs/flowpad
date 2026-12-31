/**
 * Single source of truth for user-facing status labels (worker → user lingo).
 *
 * Both the footer worker chip (``ui/src/components/footer/worker-status-label.ts``)
 * and the status indicator (``ui/src/components/agentic-progress/shared/status-indicator.tsx``)
 * import from here — there is exactly ONE label table per axis. The indicator
 * keeps its own icon/color config but sources its ``.label`` from this file, so
 * the two surfaces can never drift (previously they were two independent maps
 * with diverging wording).
 *
 * Display text is presentation, so it lives frontend-side; the backend owns the
 * status VALUES, this file owns how they read to a user.
 */
import { WorkerStatus } from './agentic-types';
import { forStatus, statusFamily } from './session-status';

/**
 * The label a worker status should READ AS, preferring the CLI's own sentence.
 *
 * ``ERROR`` is one token, and the CLI usually already wrote something far more
 * useful behind it — ``"Not logged in · Please run /login"``, ``"You've hit your
 * session limit · resets 7:50pm"``. The backend recovers that sentence into
 * ``worker_status_detail`` (see ``worker_status.tail_status_detail``); this is
 * where it wins over the generic word, so no surface has to decide for itself.
 *
 * Falls back to the table whenever there is no detail, which is every status
 * except a terminal error.
 */
export function workerStatusText(status: WorkerStatus | string | undefined, detail?: string | null): string {
  const trimmed = detail?.trim();
  if (trimmed) return trimmed;
  return WORKER_STATUS_LABEL[status as WorkerStatus] ?? WORKER_STATUS_LABEL[WorkerStatus.UNKNOWN];
}

/** Raw worker status ("what we found") → user label. */
export const WORKER_STATUS_LABEL: Record<WorkerStatus, string> = {
  [WorkerStatus.INITIALIZING]: 'Initializing',
  [WorkerStatus.IDLE]: 'Idle',
  [WorkerStatus.COMPLETE]: 'Complete',
  [WorkerStatus.ERROR]: 'Error',
  [WorkerStatus.INTERRUPTED]: 'Interrupted',
  [WorkerStatus.INACTIVE]: 'Inactive',
  [WorkerStatus.PENDING_USER]: 'Idle',
  [WorkerStatus.BACKGROUND_WORK]: 'Working in background',
  [WorkerStatus.WORKING]: 'Working',
  [WorkerStatus.THINKING]: 'Thinking',
  [WorkerStatus.TOOL_CALL]: 'Using tool',
  [WorkerStatus.TOOL_RUNNING]: 'Running tool',
  [WorkerStatus.API_ERROR]: 'API retry',
  [WorkerStatus.API_TIMEOUT]: 'Timed out',
  [WorkerStatus.UNKNOWN]: 'Unknown',
};

/** Session status → user label. A status not listed reads as the one above it. */
const SESSION_STATUS_LABEL: Record<string, string> = {
  starting: 'Starting',
  working: 'Working',
  'waiting.question': 'Question',
  'waiting.plan': 'Plan to approve',
  'waiting.permission': 'Needs permission',
  waiting: 'Waiting for you',
  ready: 'Ready',
  'ready.done': 'Done',
  'ready.goal': 'Goal met',
  'ready.interrupted': 'Interrupted',
  'ready.interrupted.user': 'Stopped',
  'ready.interrupted.app_closed': 'Cut off: Flowpad closed',
  'ready.interrupted.process_closed': 'Cut off: worker ended',
  'ready.background': 'Working in background',
  'error.turn': 'Turn failed',
  'error.turn.signed_out': 'Signed out',
  'error.turn.limit': 'Limit reached',
  'error.turn.refused': 'Refused',
  'error.turn.timeout': 'Timed out',
  'error.crashed': 'Crashed',
  'error.signed_out': 'Signed out',
  'error.not_installed': 'Not installed',
  'error.folder_not_trusted': 'Folder not trusted',
  'error.key_rejected': 'Key rejected',
  'error.budget_used': 'Budget used',
  error: 'Error',
  closing: 'Closing',
  closed: 'Closed',
};

/** The saved flags that change how a status reads. A process carries them: pass it whole. */
export type StatusFlags = { dismissed?: boolean | null; turn_cut?: boolean | null };

/** The label a session status reads as; ``dismissed`` turns a finished result into "Reviewed",
 *  ``turn_cut`` says a closed session never finished its last turn. */
export function sessionStatusLabel(status: string | null | undefined, opts: StatusFlags = {}): string {
  const s = status || 'closed';
  if (opts.dismissed && statusFamily(s) === 'ready' && s !== 'ready') return 'Reviewed';
  if (opts.turn_cut && s === 'closed') return 'Closed mid-turn';
  return forStatus(SESSION_STATUS_LABEL, s) ?? s;
}

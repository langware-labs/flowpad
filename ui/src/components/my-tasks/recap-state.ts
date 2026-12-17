import { type ComputeCall, samePerson, type Task, taskAssignee } from '@sdk';

/** What moved since a recap was made, the first of them that did. */
export type RecapReason = { what: 'messages'; count: number } | { what: 'status' | 'owner' | 'title' };

export type RecapState =
  | { state: 'never' | 'current' | 'updating' | 'checking' }
  | { state: 'stale'; reason: RecapReason }
  | { state: 'failed'; error: string; reason?: RecapReason };

type Recapped = Pick<Task, 'title' | 'status' | 'assignee' | 'assignee_id' | 'recap' | 'recap_call'>;

function movedSince(task: Recapped, messages: number | null | undefined): RecapReason | undefined {
  const was = task.recap;
  if (!was) return undefined;
  const said = (messages ?? 0) - (was.messages ?? 0);
  if (said > 0) return { what: 'messages', count: said };
  if ((was.status ?? '') !== (task.status ?? '')) return { what: 'status' };
  const [before, now] = [taskAssignee(was), taskAssignee(task)];
  if ((before || now) && !samePerson(before, now)) return { what: 'owner' };
  return (was.title ?? '') === (task.title ?? '') ? undefined : { what: 'title' };
}

/** Why a run ended with no recap; null while it works, or when it answered one. */
function failureOf(call: ComputeCall | null | undefined): string | null {
  if (!call || call.state === 'running') return null;
  if (call.state === 'completed' && call.result?.exit_code === 0 && call.result.value != null) return null;
  return call.error || call.result?.detail || 'The recap did not finish.';
}

/**
 * Where a task's recap stands. `messages` is its conversation's count (undefined while that loads: then an
 * unmoved recap is `checking`, not `current`); `call` the run `recap_call` names, as last read.
 */
export function recapState(task: Recapped, messages: number | null | undefined, call?: ComputeCall | null): RecapState {
  const reason = movedSince(task, messages);
  if (task.recap_call) {
    const error = failureOf(call);
    return error ? { state: 'failed', error, reason } : { state: 'updating' };
  }
  if (!task.recap) return { state: 'never' };
  if (reason) return { state: 'stale', reason };
  return { state: messages === undefined ? 'checking' : 'current' };
}

/** A recap worth an agent's run: there is none, it is out of date, or the last try failed. */
export const needsRecap = ({ state }: RecapState) => state === 'never' || state === 'stale' || state === 'failed';

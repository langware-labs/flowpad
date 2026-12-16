import { type ComputeCall, ComputeOp, dataManager, QueryRequest } from '@sdk';

/**
 * A task's recap, from two shipped blocks: `task-digest` reads the task (a `task.digest`), and the
 * `task-recap` agent block answers its declared output, a `task.recap`. The agent's run is a durable
 * call: started here, read again with `get_call` until it completes — the one place it is read.
 */

/** Agent runs started at once from one page: each is a small-model session. */
const AT_ONCE = 3;
let running = 0;
const queue: (() => void)[] = [];

async function slot<T>(work: () => Promise<T>): Promise<T> {
  if (running >= AT_ONCE) await new Promise<void>((go) => queue.push(go));
  running += 1;
  try {
    return await work();
  } finally {
    running -= 1;
    queue.shift()?.();
  }
}

/** Each block, looked up once. */
const blocks = new Map<string, Promise<ComputeOp>>();

function block(name: string): Promise<ComputeOp> {
  let found = blocks.get(name);
  if (!found) {
    found = dataManager.query<ComputeOp>(new QueryRequest({ type: ComputeOp.type, query: { name } })).then(([op]) => {
      if (!op) throw new Error(`This Flowpad has no ${name} block`);
      return op;
    });
    found.catch(() => blocks.delete(name));
    blocks.set(name, found);
  }
  return found;
}

/** Read the call again while it is at work. */
export const READ_EVERY_MS = 2000;

/** Recap `taskId`: `onRead` gets the call each time it is read, until it is no longer running. Its place
 *  among the AT_ONCE is held until then. Throws when the task cannot be read. */
export function startTaskRecap(taskId: string, onRead: (call: ComputeCall) => void): Promise<void> {
  return slot(async () => {
    const [digest, op] = await Promise.all([block('task-digest').then((d) => d.call({ task: taskId })), block('task-recap')]);
    if (digest.exit_code !== 0 || digest.value == null) throw new Error(digest.detail || `Could not read task ${taskId}`);
    const callId = (await op.start(digest.value)).call_id;
    for (;;) {
      const call = await op.get_call(callId);
      onRead(call);
      if (call.state !== 'running') return;
      await new Promise((go) => setTimeout(go, READ_EVERY_MS));
    }
  });
}

/** A completed call's recap, or why there is none; `null` while it runs. */
export function recapOf(call: ComputeCall | undefined): { value: unknown } | { error: string } | null {
  if (!call || call.state === 'running') return null;
  const result = call.result;
  if (call.state === 'completed' && result?.exit_code === 0 && result.value != null) return { value: result.value };
  return { error: call.error || result?.detail || 'The recap did not finish.' };
}

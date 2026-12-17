import { useEffect, useRef, useState } from 'react';
import type { ComputeCall, Task } from '@sdk';

/** Read a run again while it is at work. */
const READ_EVERY_MS = 2000;

/**
 * The runs `tasks` name (`recap_call`), by run id, each read until it ends. A finished run's recap arrives
 * on its task; the run itself is read for what the task does not say: that it failed, and why.
 */
export function useRecapCalls(tasks: Task[]): Record<string, ComputeCall> {
  const [calls, setCalls] = useState<Record<string, ComputeCall>>({});
  const reading = useRef(new Set<string>());
  const open = useRef(true);

  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  useEffect(() => {
    for (const task of tasks) {
      const id = task.recap_call;
      if (!id || reading.current.has(id)) continue;
      reading.current.add(id);
      void (async () => {
        while (open.current) {
          const call = await task.readRecapCall().catch(() => undefined);
          // The task names another run by now, or none: this one is over.
          if (call === null || (call && call.call_id !== id)) return;
          if (call) {
            setCalls((c) => (c[id]?.state === call.state ? c : { ...c, [id]: call }));
            if (call.state !== 'running') return;
          }
          await new Promise((go) => setTimeout(go, READ_EVERY_MS));
        }
      })();
    }
  }, [tasks]);

  return calls;
}

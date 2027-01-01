import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useLingui } from '@lingui/react/macro';
import {
  AgenticProcess,
  TypeId,
  dataContext,
  isSessionError,
  startedWorker,
  startWorker,
  type ProjectChoice,
  type WorkerStart,
} from '@sdk';
import { onContextChanged } from '@sdk/types/context-relation';
import { handleLaunchFailure } from '@src/components/launch-failure/LaunchFailureCard';
import { useEntity } from '@src/hooks/entity-hooks';
import { errorDetail } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { withProject } from './ask-project';

/** What a button that starts a worker says. Which project, and whether the item already has a session, is the backend's. */
export interface ContextWorkerStart extends Omit<WorkerStart, 'prompt'> {
  /** The first prompt, written on the click. */
  prompt?: () => string | Promise<string>;
  /** When the item has a session: open it, or open it and send it the prompt. */
  whenOpen?: 'open' | 'send';
  /** False: it needs a project, so "Run (Skip project)" is not offered. */
  canSkip?: boolean;
  /** False: no person is at it (a closed tab), so without a project it does not run. */
  canAsk?: boolean;
  /** The project the person just said, in a dialog of the button's own (Forward session). */
  chosen?: ProjectChoice;
}

/**
 * Start a worker on `item`, or find the session it already has; asks for a project when it has none. Null: the
 * question was closed. Opens nothing.
 */
export async function startContextWorker(
  item: TypeId | null,
  { prompt: write, whenOpen = 'open', canSkip, canAsk, chosen, ...start }: ContextWorkerStart,
): Promise<{ status: 'started' | 'exists'; process_id: string } | null> {
  const prompt = await write?.();
  const done = await withProject((choice = chosen) => startWorker(item, { ...start, prompt }, choice), {
    canSkip,
    canAsk,
  });
  if (done?.status === 'exists' && whenOpen === 'send' && prompt) {
    const session = await AgenticProcess.getById<AgenticProcess>(done.process_id);
    // Idle: runs now (resolves when the turn ends). Busy: queued.
    void session?.promptOrEnqueue(prompt).catch((err) => console.error('[context-worker] send failed', err));
  }
  return done;
}

/**
 * The click of every button that starts a worker: start or find the session, and open it. One at a time. A worker that
 * is not ready to run (not installed, signed out) shows the card that fixes it; `onFailureCard` makes way for the card.
 */
export function useStartWorker() {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [starting, setStarting] = useState(false);
  const running = useRef(false);

  const start = useCallback(
    async function begin(
      item: TypeId | null,
      what: ContextWorkerStart,
      onFailureCard?: () => void,
    ): Promise<AgenticProcess | null> {
      if (running.current) return null;
      running.current = true;
      setStarting(true);
      try {
        const done = await startContextWorker(item, what);
        return done && (await navigation.openShellProcess(done.process_id));
      } catch (err) {
        console.error('[context-worker] start failed', err);
        if (handleLaunchFailure(err, () => begin(item, what), what.worker)) onFailureCard?.();
        else notify.error({ title: t`Failed to start session`, message: errorDetail(err) || undefined });
        return null;
      } finally {
        running.current = false;
        setStarting(false);
      }
    },
    [navigation, t],
  );
  return { start, starting };
}

/** The session `item` comes back to, running or ended, kept up to date; null when it has none, or it failed. */
export function useItemSession(item: TypeId | null, key = ''): AgenticProcess | null {
  // None where no session can run (the hub).
  const target = dataContext.caps.terminals ? (item?.toString() ?? '') : '';
  const queries = useQueryClient();
  const { data: processId } = useQuery({
    queryKey: ['started-worker', target, key],
    queryFn: () => startedWorker(new TypeId(target), key),
    enabled: !!target,
  });
  // Watched, or the backend does not say that a session was linked.
  useEntity(target ? item : null, { watch: true });
  useEffect(() => {
    if (!target) return;
    return onContextChanged(
      new TypeId(target),
      () => void queries.invalidateQueries({ queryKey: ['started-worker', target] }),
    );
  }, [queries, target]);
  const { data: session } = useEntity<AgenticProcess>(processId ? new TypeId(AgenticProcess.type, processId) : null, {
    watch: true,
  });
  return session && !isSessionError(session.status) ? session : null;
}

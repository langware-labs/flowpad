import { useCallback, useRef, useState } from 'react';
import type { Project } from '@sdk';

/** What a "which project?" question came back with. `picked` tells a project the
 *  user just chose from one that was already saved — only the first is new to remember. */
export type ProjectChoice =
  | { kind: 'project'; project: Project; picked: boolean }
  | { kind: 'scratch' }
  | { kind: 'cancelled' };

/**
 * Asks the user for a project and hands back the answer — nothing else. It does
 * not save the choice and does not run anything with it; the caller does both,
 * separately, with the project in hand.
 *
 * The caller renders `<OpenProjectComponent {...dialogProps} />`. `chooseProject`
 * opens it and resolves once: a pick → that project, "Run (Skip project)" →
 * scratch (offered only with `allowScratch`), closed without either → cancelled.
 */
export function useProjectChoice(wording: {
  /** Adapts the picker dialog's title + description (see OpenProjectComponent). */
  trigger: 'map' | 'gate';
  remoteProjectName?: string | null;
  remoteProjectId: string | null;
  taskId?: string | null;
}) {
  const [asking, setAsking] = useState<{ allowScratch: boolean } | null>(null);
  const answerRef = useRef<((choice: ProjectChoice) => void) | null>(null);

  // First answer wins: the picker closes itself after a pick, and that close
  // must not turn the pick into a cancel.
  const answer = useCallback((choice: ProjectChoice) => {
    const resolve = answerRef.current;
    answerRef.current = null;
    setAsking(null);
    resolve?.(choice);
  }, []);

  const chooseProject = useCallback(
    ({ allowScratch = false }: { allowScratch?: boolean } = {}) =>
      new Promise<ProjectChoice>((resolve) => {
        answerRef.current?.({ kind: 'cancelled' });
        answerRef.current = resolve;
        setAsking({ allowScratch });
      }),
    [],
  );

  const dialogProps = {
    open: !!asking,
    onOpenChange: (next: boolean) => {
      if (!next) answer({ kind: 'cancelled' });
    },
    onPicked: (project: Project) => answer({ kind: 'project', project, picked: true }),
    onSkipProject: asking?.allowScratch ? () => answer({ kind: 'scratch' }) : undefined,
    trigger: wording.trigger,
    remoteProjectName: wording.remoteProjectName ?? undefined,
    taskId: wording.taskId ?? undefined,
    remoteProjectId: wording.remoteProjectId,
  };

  return { chooseProject, dialogProps };
}

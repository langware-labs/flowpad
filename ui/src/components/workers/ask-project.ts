import type { NeedsProject, ProjectChoice } from '@sdk';
import { createOverlayStore } from '@src/store/create-overlay-store';

interface ProjectQuestion {
  /** The sender's project it comes from, when it came from another computer. */
  from: NeedsProject;
  /** Offers "Run (Skip project)". */
  canSkip: boolean;
  /** The first answer counts: the picker also closes itself after a pick. `null`: closed without one. */
  answer: (choice: ProjectChoice | null) => void;
}

/** "Which project?", while it waits for the person: `AskProjectHost` shows it. */
const overlay = createOverlayStore<ProjectQuestion>();
export const useProjectQuestion = overlay.useStore;

const ask = (from: NeedsProject, canSkip: boolean) =>
  new Promise<ProjectChoice | null>((resolve) => {
    useProjectQuestion.getState().payload?.answer(null);
    const question: ProjectQuestion = {
      from,
      canSkip,
      answer: (choice) => {
        if (useProjectQuestion.getState().payload === question) overlay.close();
        resolve(choice);
      },
    };
    overlay.open(question);
  });

const needsProject = (answer: unknown): answer is NeedsProject =>
  (answer as Partial<NeedsProject> | null)?.status === 'needs_project';

/**
 * Run what works in a project. When it has none, the person says which one and it runs again with their choice; null
 * when they close the question, or nobody is there to ask (`canAsk: false`): nothing ran.
 */
export async function withProject<T>(
  run: (choice?: ProjectChoice) => Promise<T>,
  { canSkip = true, canAsk = true }: { canSkip?: boolean; canAsk?: boolean } = {},
): Promise<Exclude<T, NeedsProject> | null> {
  const answer = await run();
  if (!needsProject(answer)) return answer as Exclude<T, NeedsProject>;
  if (!canAsk) return null;
  const choice = await ask(answer, canSkip);
  return choice && ((await run(choice)) as Exclude<T, NeedsProject>);
}

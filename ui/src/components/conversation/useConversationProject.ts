import { useCallback, useMemo } from 'react';
import type { Project } from '@sdk';
import type { ITask } from '@sdk/entities/task';
import type { IConversation } from '@sdk/entities/conversation';
import { loadSavedProject, rememberProject } from './apply-project-choice';
import { type ProjectChoice, useProjectChoice } from './useProjectChoice';
import { loadProjectMapping } from './useProjectMapping';
import { useProjectMappingSync } from './useProjectMappingSync';

/** A conversation's two project questions, kept apart: which project to work in
 *  now, and remembering an answer for next time. Neither starts anything. */
export interface ConversationProject {
  /** The project to work in: the one the conversation is filed under, else the
   *  user's pick. `allowScratch` offers "Run (Skip project)". */
  resolveProject: (opts: { allowScratch: boolean }) => Promise<ProjectChoice>;
  /** File the conversation under a picked project. Best-effort; resolves to whether it landed. */
  rememberProject: (project: Project) => Promise<boolean>;
}

/** No picker on this surface: the project it is already filed under, else the scratch folder; nothing to remember. */
export function savedOrScratch(subject: Parameters<typeof loadSavedProject>[0]): ConversationProject {
  return {
    resolveProject: async () => {
      const project = await loadSavedProject(subject, await loadProjectMapping());
      return project ? { kind: 'project', project, picked: false } : { kind: 'scratch' };
    },
    rememberProject: () => Promise.resolve(false),
  };
}

/**
 * The project side of a conversation (and its task, when it has one): answers
 * "which project?" for anything that needs a folder — Start session, Forward to
 * worker, Implement plan — and keeps the conversation filed on its own
 * (`useProjectMappingSync`). The caller renders
 * `<OpenProjectComponent {...dialogProps} />` for the picker.
 */
export function useConversationProject(
  task: ITask | null | undefined,
  conversation?: IConversation | null,
  /** False where no local project can be mapped (the hub page): the mapping is never read. */
  { enabled = true }: { enabled?: boolean } = {},
): { project: ConversationProject; dialogProps: ReturnType<typeof useProjectChoice>['dialogProps'] } {
  useProjectMappingSync(task, conversation, { enabled });

  const remoteProjectId = conversation?.remote_project_id ?? null;
  const { chooseProject, dialogProps } = useProjectChoice({
    trigger: remoteProjectId ? 'map' : 'gate',
    remoteProjectName: conversation?.remote_project_name,
    remoteProjectId,
    taskId: task?.id,
  });

  const resolveProject = useCallback(
    async ({ allowScratch }: { allowScratch: boolean }): Promise<ProjectChoice> => {
      // The hub page has no local folder to pick or run in.
      if (!enabled) return { kind: 'cancelled' };
      const saved = await loadSavedProject({ task, conversation }, await loadProjectMapping());
      if (saved) return { kind: 'project', project: saved, picked: false };
      return chooseProject({ allowScratch });
    },
    [enabled, task, conversation, chooseProject],
  );

  const remember = useCallback(
    (project: Project) => rememberProject({ task, conversation }, project),
    [task, conversation],
  );

  const project = useMemo(() => ({ resolveProject, rememberProject: remember }), [resolveProject, remember]);
  return { project, dialogProps };
}

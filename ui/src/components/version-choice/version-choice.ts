import { create } from 'zustand';
import { KeepVersion, Project } from '@sdk';
import { describeApiError } from '@src/lib/error-message';

/** A publish refused because someone else published a change to the same lines. */
interface VersionConflict {
  project_id: string;
  files: string[];
  /** Set when one asset was published alone: the choice is about it, never the whole project. */
  rel_path?: string;
}

interface VersionChoice extends VersionConflict {
  /** The person is not publishing already: the choice does, which the window says. */
  publishes?: { commits: boolean };
}

interface VersionQuestion extends VersionChoice {
  answer: (keep: KeepVersion | null) => void;
}

/** The choices waiting for the person, oldest first: `VersionChoiceHost` shows one at a time. */
export const useVersionChoiceStore = create<{ asked: VersionQuestion[] }>(() => ({ asked: [] }));

function conflictOf(error: unknown): VersionConflict | null {
  if (describeApiError(error).code !== 'asset_conflict') return null;
  const data = (error as { response: { data: { data: Partial<VersionConflict> } } }).response.data.data;
  return data.project_id && data.files?.length
    ? { project_id: data.project_id, files: data.files, rel_path: data.rel_path }
    : null;
}

const ask = (conflict: VersionChoice) =>
  new Promise<KeepVersion | null>((resolve) => {
    const question: VersionQuestion = {
      ...conflict,
      answer: (keep) => {
        useVersionChoiceStore.setState(({ asked }) => ({ asked: asked.filter((q) => q !== question) }));
        resolve(keep);
      },
    };
    useVersionChoiceStore.setState(({ asked }) => ({ asked: [...asked, question] }));
  });

/**
 * Run what publishes this computer's files. When someone else published a change to the same lines, the person
 * chooses whose stays and it runs again (with the choice, for an asset published alone); choosing neither fails it
 * with the refusal.
 */
export async function withVersionChoice<T>(publish: (keep?: KeepVersion) => Promise<T>): Promise<T> {
  try {
    return await publish();
  } catch (error) {
    const conflict = conflictOf(error);
    const keep = conflict && (await ask(conflict));
    if (!keep) throw error;
    if (conflict.rel_path) return publish(keep);
    await new Project({ id: conflict.project_id }).keepVersion(keep);
    return publish();
  }
}

/**
 * Choose for what an update found (`version_conflicts`), before anything is published: the choice publishes the
 * project, with a git project's changes (*commits*) committed and pushed first. Choosing neither changes nothing.
 */
export async function chooseVersion(project: Project, commits: boolean): Promise<void> {
  const keep = await ask({ project_id: project.id, files: project.version_conflicts, publishes: { commits } });
  if (keep) await project.keepVersion(keep, { commitChanges: commits });
}

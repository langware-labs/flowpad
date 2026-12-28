import { create } from 'zustand';
import { KeepVersion, Project } from '@sdk';
import { describeApiError } from '@src/lib/error-message';

/** A publish refused because someone else published a change to the same lines. */
interface VersionConflict {
  project_id: string;
  files: string[];
}

interface VersionChoiceStore {
  asked: (VersionConflict & { answer: (keep: KeepVersion | null) => void }) | null;
}

/** The choice on the screen, shown by `VersionChoiceHost`. */
export const useVersionChoiceStore = create<VersionChoiceStore>(() => ({ asked: null }));

function conflictOf(error: unknown): VersionConflict | null {
  if (describeApiError(error).code !== 'asset_conflict') return null;
  const data = (error as { response: { data: { data: Partial<VersionConflict> } } }).response.data.data;
  return data.project_id && data.files?.length ? { project_id: data.project_id, files: data.files } : null;
}

const ask = (conflict: VersionConflict) =>
  new Promise<KeepVersion | null>((resolve) => {
    const answer = (keep: KeepVersion | null) => {
      useVersionChoiceStore.setState({ asked: null });
      resolve(keep);
    };
    useVersionChoiceStore.setState({ asked: { ...conflict, answer } });
  });

/**
 * Run what publishes this computer's files. When someone else published a change to the same lines, the person
 * chooses whose stays and it runs again; choosing neither fails it with the refusal.
 */
export async function withVersionChoice<T>(publish: () => Promise<T>): Promise<T> {
  try {
    return await publish();
  } catch (error) {
    const conflict = conflictOf(error);
    const keep = conflict && (await ask(conflict));
    if (!keep) throw error;
    await new Project({ id: conflict.project_id }).keepVersion(keep);
    return publish();
  }
}

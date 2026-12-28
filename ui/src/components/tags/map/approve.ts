import { dataManager, TypeId } from '@sdk';
import { Tag } from '@sdk/entities/tag';
import { tagAncestors } from '@sdk/tags/grammar';
import { errorMessage, errorStatus } from '@src/lib/error-message';
import { runLimited } from '@src/lib/run-limited';
import type { LaidMap } from './tag-map';

export interface Approval {
  /** How many tags it saved. */
  saved: number;
  /** By tag, the things of the map there is nothing left to do for: the tag is on them, or they are gone. */
  done: Map<string, Set<string>>;
  /** By tag, the things it could not be put on, each with the reason. */
  failed: Map<string, Map<string, string>>;
}

/**
 * Save the new tags among `asked` and the new ones above them, as stated, then put each on its things: one write per
 * thing, with all its tags. It can be cut off anywhere: the map still says what is not done, and the next one does that.
 */
export async function approve(
  { tags, left, statusOf }: LaidMap,
  asked: string[],
  project: string | null,
  progress: (done: number, of: number) => void,
): Promise<Approval> {
  const saved = [...new Set(asked.flatMap((name) => tagAncestors(name, true)))].filter(
    (name) => statusOf(name) === 'new',
  );
  const names = [...new Set([...saved, ...asked])];
  for (const name of saved) {
    const { title, description, color, icon_key } = tags.get(name)!;
    // `edit` makes it when nobody has: what was approved is what this screen says.
    await Tag.edit(name, { title, description, color, icon_key, status: 'stated' }, project);
  }

  const waiting = new Map<string, string[]>();
  for (const name of names) {
    for (const id of left.get(name) ?? []) waiting.set(id, [...(waiting.get(id) ?? []), name]);
  }
  let at = 0;
  progress(at, waiting.size);
  const { failed: refused } = await runLimited([...waiting], async ([id, on]) => {
    try {
      const thing = await dataManager.getByTypeId(new TypeId(id));
      await thing?.addTag(...on);
    } catch (error) {
      if (errorStatus(error) !== 404) throw error;
    } finally {
      progress(++at, waiting.size);
    }
  });
  const failed: Approval['failed'] = new Map();
  for (const { item, error } of refused) {
    const [id, on] = item;
    for (const name of on) failed.set(name, new Map(failed.get(name)).set(id, errorMessage(error, '')));
  }
  const done = names.map((name) => {
    const items = tags.get(name)?.items ?? [];
    return [name, new Set(items.filter((id) => !failed.get(name)?.has(id)))] as const;
  });
  return { saved: saved.length, done: new Map(done), failed };
}

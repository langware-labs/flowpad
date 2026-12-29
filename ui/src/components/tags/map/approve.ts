import { dataManager, TypeId, type AnyEntity } from '@sdk';
import { Tag } from '@sdk/entities/tag';
import { tagAncestors } from '@sdk/tags/grammar';
import { errorMessage, errorStatus } from '@src/lib/error-message';
import { runLimited } from '@src/lib/run-limited';
import type { LaidMap, MapTag } from './tag-map';

/** By tag, the things that could not be changed, each with the reason. */
type Failed = Map<string, Map<string, string>>;
type Progress = (done: number, of: number) => void;

export interface Approval {
  /** The tags it saved. */
  saved: Set<string>;
  /** By tag, the things of the map there is nothing left to do for: the tag is on them, or they are gone. */
  done: Map<string, Set<string>>;
  failed: Failed;
}

/** Change the things of each tag: one write per thing, with all its tags. One that is gone is done. */
async function eachThing(
  of: [name: string, ids: string[]][],
  write: (thing: AnyEntity, names: string[]) => Promise<void>,
  progress: Progress,
): Promise<Failed> {
  const names = new Map<string, string[]>();
  for (const [name, ids] of of) for (const id of ids) names.set(id, [...(names.get(id) ?? []), name]);
  let at = 0;
  progress(at, names.size);
  const { failed: refused } = await runLimited([...names], async ([id, on]) => {
    try {
      const thing = await dataManager.getByTypeId(new TypeId(id));
      if (thing) await write(thing, on);
    } catch (error) {
      if (errorStatus(error) !== 404) throw error;
    } finally {
      progress(++at, names.size);
    }
  });
  const failed: Failed = new Map();
  for (const { item, error } of refused) {
    const [id, on] = item;
    for (const name of on) failed.set(name, new Map(failed.get(name)).set(id, errorMessage(error, '')));
  }
  return failed;
}

/** What an approval of `asked` saves: the new tags among them, and the new ones above. */
export const savedBy = ({ statusOf }: LaidMap, asked: string[]) =>
  new Set(asked.flatMap((name) => tagAncestors(name, true)).filter((name) => statusOf(name) === 'new'));

/**
 * Save the new tags among `asked` and the new ones above them, as stated, then put each on its things. It can be cut
 * off anywhere: the map still says what is not done, and the next one does that.
 */
export async function approve(
  laid: LaidMap,
  asked: string[],
  project: string | null,
  progress: Progress,
): Promise<Approval> {
  const { tags, left } = laid;
  const saved = savedBy(laid, asked);
  const names = [...new Set([...saved, ...asked])];
  for (const name of saved) {
    const { title, description, color, icon_key } = tags.get(name)!;
    // `edit` makes it when nobody has: what was approved is what this screen says.
    await Tag.edit(name, { title, description, color, icon_key, status: 'stated' }, project);
  }
  const waiting = names.map((name): [string, string[]] => [name, left.get(name) ?? []]);
  const failed = await eachThing(waiting, (thing, on) => thing.addTag(...on), progress);
  const done = names.map((name) => {
    const items = tags.get(name)?.items ?? [];
    return [name, new Set(items.filter((id) => !failed.get(name)?.has(id)))] as const;
  });
  return { saved, done: new Map(done), failed };
}

/**
 * Take an approval back (`LaidMap.approved`): off the things first, then out of the project. Still on a thing, it stays:
 * the answer is those things, each with the reason.
 */
export async function unapprove({ name, approved }: MapTag, project: string | null, progress: Progress) {
  const failed = await eachThing([[name, approved ?? []]], (thing) => thing.removeTag(name), progress);
  if (!failed.size) await Tag.remove(name, { project });
  return failed.get(name);
}

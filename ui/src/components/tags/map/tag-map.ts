import { isTagEditable, RESERVED_TAG_ROOTS, type TagNode, type TagStatus } from '@sdk/entities/tag';
import { movedTag, tagAncestors, tagIsWithin, tagTreeRows } from '@sdk/tags/grammar';
import type { GraphNodePayload, GraphPayload } from '@src/components/graph-view/graph/loadDepGraph';
import { tagFields, type TagDraft } from '../quick/TagEditForm';
import { indexTagTree, itemKey, type Definition } from '../tag-browser-model';
import type { Approval } from './approve';

/** One tag of the file (`MappedTagSpec`): what a new one says, and the things (typeids) it is not on yet. */
export interface MapTag {
  name: string;
  title?: string | null;
  description?: string | null;
  color?: string | null;
  icon_key?: string | null;
  items: string[];
  /** Saved by an approval on this map: the things it was put on. */
  approved?: string[] | null;
}

/** A `tags.map` value (`TagMapSpec`): the tags of a subject. The project does not have the new ones. */
export interface TagMap {
  subject: string;
  project: string | null;
  noun: string;
  tags: MapTag[];
}

/** `new`: only in the map. null: nobody said what it means, in the project or here: it is only a name. */
export type MapStatus = TagStatus | 'new' | null;

/** What a name of old is called now, by the name of old. */
const renamed = (project: TagNode[]) => new Map(project.flatMap((tag) => tag.was.map((old) => [old, tag.name])));

/** The tags by the names the project has for them today: one renamed since the map was made is followed. */
export function today(tags: MapTag[], project: TagNode[]): MapTag[] {
  const moved = renamed(project);
  // A renamed tag is still in use by its old name while its things are changed.
  const has = new Set(project.map((tag) => tag.name).filter((name) => !moved.has(name)));
  const named = new Map<string, MapTag>();
  for (const tag of tags) {
    const old = has.has(tag.name)
      ? undefined
      : tagAncestors(tag.name, true)
          .reverse()
          .find((up) => moved.has(up));
    const name = old ? movedTag(tag.name, old, moved.get(old)!) : tag.name;
    if (!named.has(name)) named.set(name, { ...tag, name });
  }
  return [...named.values()];
}

/** The one tag all of them are under, or ''. */
export const topOf = (tags: MapTag[]) => {
  const [top = '', ...more] = new Set(tags.map((tag) => tag.name.split('.')[0]));
  return more.length ? '' : top;
};

/**
 * The map's tags over the project's: one tree with what is on each. What a tag of the project says is never read from
 * the map. `docs` are the map's things that are still there.
 */
export function layMap(
  { tags: given, project }: TagMap,
  tree: TagNode[],
  graph: GraphPayload,
  docs: ReadonlyMap<string, GraphNodePayload>,
) {
  const saved = new Map(tree.map((tag) => [tag.name, tag]));
  const old = renamed(tree);
  const tags = new Map(today(given, tree).map((tag) => [tag.name, tag]));
  const root = tags.size > 1 ? topOf([...tags.values()]) : '';

  const things = new Map(docs);
  for (const node of graph.nodes ?? []) {
    if (node.type !== 'tag' && (node.properties?.project_id ?? null) === project) things.set(itemKey(node), node);
  }
  const edges = (graph.edges ?? []).filter(({ kind, from }) => kind === 'bound' && things.has(itemKey(from)));
  const on = new Map<string, Set<string>>();
  for (const { from, to } of edges) on.set(to.id, (on.get(to.id) ?? new Set()).add(itemKey(from)));
  /** What each tag is not on yet. */
  const left = new Map<string, string[]>();
  /** The tags approved here, each as it would be `new` again; null once something else has it too. */
  const approved = new Map<string, MapTag | null>();
  for (const { name, items, approved: put } of tags.values()) {
    const has = on.get(name) ?? new Set<string>();
    const node = saved.get(name);
    if (put && node?.id) {
      const all = new Set([...items, ...put.filter((id) => has.has(id))]);
      const ours = isTagEditable(node) && node.count === has.size && [...has].every((id) => all.has(id));
      const { title, description, color, icon_key } = node;
      const back = { name, title, description, color, icon_key, items: [...all], approved: [...has] };
      approved.set(name, ours ? back : null);
    }
    const missing = items.filter((id) => things.has(id) && !has.has(id));
    if (missing.length) left.set(name, missing);
    for (const id of missing) edges.push({ kind: 'bound', from: things.get(id)!, to: { type: 'tag', id: name } });
  }
  /**
   * What goes when the approval of `name` is taken back: it, those approved under it, and each group above that is
   * left on nothing with no other approved tag. Empty when something else has one of them.
   */
  const undo = (name: string): MapTag[] => {
    const under = (up: string) => [...approved.keys()].filter((one) => tagIsWithin(one, up));
    if (!approved.has(name)) return [];
    const names = new Set(under(name));
    for (const up of tagAncestors(name).reverse()) {
      if (!saved.has(up)) continue;
      if (approved.get(up)?.approved?.length !== 0 || under(up).some((one) => one !== up && !names.has(one))) break;
      names.add(up);
    }
    const back = [...names].map((one) => approved.get(one)!);
    return back.every(Boolean) ? back : [];
  };

  const rows = tagTreeRows([...tags.keys()], root);
  const index = indexTagTree(root, rows, new Map<string, Definition>([...tags, ...saved]), {
    nodes: [...things.values()],
    edges,
  });
  const statusOf = (name: string): MapStatus =>
    saved.get(name)?.status ?? (tags.has(name) && !saved.has(name) ? 'new' : null);
  /** The tags of the project that move with `name`. A rename takes what is under a tag along, so only the top ones. */
  const owned = (name: string) => {
    const own = [...tags.keys()].filter((one) => tagIsWithin(one, name) && statusOf(one) !== 'new');
    return own.filter((one) => !own.some((up) => up !== one && tagIsWithin(one, up)));
  };
  return {
    root,
    rows,
    index,
    tags,
    left,
    approved,
    undo,
    owned,
    statusOf,
    /** Not in the project: a new tag, or a name that only has new ones under it. */
    mapOnly: (name: string) => !saved.has(name),
    /** What Approve has to do: the new tags, and those not on all their things. */
    todo: [...tags.keys()].filter((name) => statusOf(name) === 'new' || left.has(name)),
    /** Why a tag, `was` until now, cannot be called `name`. A name of old still means the tag that had it. */
    taken: (name: string, was?: string): 'map' | 'project' | 'reserved' | null =>
      tags.has(name)
        ? 'map'
        : saved.has(name) ||
            tagAncestors(name, true).some((up) => old.has(up) && !(was && tagIsWithin(old.get(up)!, was)))
          ? 'project'
          : RESERVED_TAG_ROOTS.has(name.split('.')[0])
            ? 'reserved'
            : null,
  };
}
export type LaidMap = ReturnType<typeof layMap>;

/** A tag that is only on the map (`mapOnly`), and those under it, under a new name; it says what its form says. */
export const editTag = (
  tags: MapTag[],
  name: string,
  next: string,
  draft: TagDraft | null,
  mapOnly: (name: string) => boolean,
) => {
  const all = !draft || tags.some((tag) => tag.name === name) ? tags : [...tags, { name, items: [] }];
  return all.map((tag) => {
    if (!tagIsWithin(tag.name, name) || !mapOnly(tag.name)) return tag;
    const said = draft && tag.name === name ? tagFields(draft) : {};
    return { ...tag, ...said, name: movedTag(tag.name, name, next) };
  });
};

/** The map with `changed` in the place of its tags of the same names. */
export const putTags = (tags: MapTag[], changed: MapTag[]) => {
  const by = new Map(changed.map((tag) => [tag.name, tag]));
  return tags.map((tag) => by.get(tag.name) ?? tag);
};

export const dropTag = (tags: MapTag[], name: string) => tags.filter((tag) => tag.name !== name);

/** The map after an approval: what is done is no longer waiting, and a tag it saved remembers it. */
export const settle = (tags: MapTag[], { saved, done }: Approval) =>
  tags.map((tag) => {
    const put = done.get(tag.name);
    if (!put) return tag;
    const items = tag.items.filter((id) => !put.has(id));
    if (!tag.approved && !saved.has(tag.name)) return { ...tag, items };
    return { ...tag, items, approved: [...new Set([...(tag.approved ?? []), ...put])] };
  });

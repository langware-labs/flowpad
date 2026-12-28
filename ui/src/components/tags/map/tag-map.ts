import { RESERVED_TAG_ROOTS, type TagNode, type TagStatus } from '@sdk/entities/tag';
import { tagAncestors, tagIsWithin, tagTreeRows } from '@sdk/tags/grammar';
import type { GraphNodePayload, GraphPayload } from '@src/components/graph-view/graph/loadDepGraph';
import { tagFields, type TagDraft } from '../quick/TagEditForm';
import { indexTagTree, itemKey, type Definition } from '../tag-browser-model';

/** One tag of the file (`MappedTagSpec`): what a new one says, and the things (typeids) it is not on yet. */
export interface MapTag {
  name: string;
  title?: string | null;
  description?: string | null;
  color?: string | null;
  icon_key?: string | null;
  items: string[];
}

/** A `tags.map` value (`TagMapSpec`): the tags of a subject. The project does not have the new ones. */
export interface TagMap {
  subject: string;
  project: string | null;
  noun: string;
  tags: MapTag[];
}

/** `new`: only in the map. null: the project uses the name, and nobody said what it means. */
export type MapStatus = TagStatus | 'new' | null;

/** The tags by the names the project has for them today: one renamed since the map was made is followed. */
export function today(tags: MapTag[], project: TagNode[]): MapTag[] {
  const moved = new Map(project.flatMap((tag) => tag.was.map((old) => [old, tag.name])));
  // A renamed tag is still in use by its old name while its things are changed.
  const has = new Set(project.map((tag) => tag.name).filter((name) => !moved.has(name)));
  const named = new Map<string, MapTag>();
  for (const tag of tags) {
    const old = has.has(tag.name)
      ? undefined
      : tagAncestors(tag.name, true)
          .reverse()
          .find((up) => moved.has(up));
    const name = old ? moved.get(old)! + tag.name.slice(old.length) : tag.name;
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
  const tags = new Map(today(given, tree).map((tag) => [tag.name, tag]));
  const root = tags.size > 1 ? topOf([...tags.values()]) : '';

  const things = new Map(docs);
  for (const node of graph.nodes ?? []) {
    if (node.type !== 'tag' && (node.properties?.project_id ?? null) === project) things.set(itemKey(node), node);
  }
  const edges = (graph.edges ?? []).filter(({ kind, from }) => kind === 'bound' && things.has(itemKey(from)));
  const on = new Set(edges.map(({ from, to }) => `${to.id} ${itemKey(from)}`));
  /** What each tag is not on yet. */
  const left = new Map<string, string[]>();
  for (const { name, items } of tags.values()) {
    const missing = items.filter((id) => things.has(id) && !on.has(`${name} ${id}`));
    if (missing.length) left.set(name, missing);
    for (const id of missing) edges.push({ kind: 'bound', from: things.get(id)!, to: { type: 'tag', id: name } });
  }

  const rows = tagTreeRows([...tags.keys()], root);
  const index = indexTagTree(root, rows, new Map<string, Definition>([...tags, ...saved]), {
    nodes: [...things.values()],
    edges,
  });
  const statusOf = (name: string): MapStatus =>
    saved.get(name)?.status ?? (tags.has(name) && !saved.has(name) ? 'new' : null);
  return {
    root,
    rows,
    index,
    tags,
    left,
    statusOf,
    /** What Approve has to do: the new tags, and those not on all their things. */
    todo: [...tags.keys()].filter((name) => statusOf(name) === 'new' || left.has(name)),
    /** Why a tag cannot be called `name`. */
    taken: (name: string): 'map' | 'project' | 'reserved' | null =>
      tags.has(name)
        ? 'map'
        : saved.has(name)
          ? 'project'
          : RESERVED_TAG_ROOTS.has(name.split('.')[0])
            ? 'reserved'
            : null,
  };
}
export type LaidMap = ReturnType<typeof layMap>;

/** A new tag as edited, under its new name; the new tags under it (`isNew`) move with it. */
export const editTag = (
  tags: MapTag[],
  name: string,
  next: string,
  draft: TagDraft,
  isNew: (name: string) => boolean,
) =>
  tags.map((tag) => {
    if (tag.name === name) return { ...tag, ...tagFields(draft), name: next };
    return tagIsWithin(tag.name, name) && isNew(tag.name) ? { ...tag, name: next + tag.name.slice(name.length) } : tag;
  });

export const dropTag = (tags: MapTag[], name: string) => tags.filter((tag) => tag.name !== name);

/** The map after an approval: what is `done` leaves it. */
export const settle = (tags: MapTag[], done: ReadonlyMap<string, ReadonlySet<string>>) =>
  tags.map((tag) => ({ ...tag, items: tag.items.filter((id) => !done.get(tag.name)?.has(id)) }));

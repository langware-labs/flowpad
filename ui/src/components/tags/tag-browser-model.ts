import type { GraphEndpoint, GraphNodePayload, GraphPayload } from '../graph-view/graph/loadDepGraph';
import type { ITag, TagStatus } from '@sdk/entities/tag';
import { tagIsWithin, toTags } from '@sdk/tags/grammar';
import type { LwBasis } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';
import { humanizeType } from '@src/utils/humanize';

export type TagBranch = {
  name: string;
  /** The name it is defined by: a project's own tag has its project's in front, which `name` leaves out. */
  full?: string;
  label: string;
  search: string;
  entityId?: string;
  system: boolean;
  title: string;
  description: string;
  color: string | null;
  iconKey: string | null;
  status: TagStatus | null;
  events: number;
  /** Where its first block, or one under it, stands in the statements docs. Infinity: it has none. */
  place: number;
  parent: string;
  children: TagBranch[];
  items: Set<GraphNodePayload>;
  counts: Map<string, number>;
  descendants: Map<string, number>;
};

export const itemKey = ({ type, id }: GraphEndpoint) => `${type}-${id}`;
/** The type an item is shown as: a document with statements is counted, filtered and drawn as Statements. */
export const shownType = ({ type, properties }: GraphNodePayload) =>
  typeof properties?.shown_as === 'string' ? properties.shown_as : type;
export const leaf = (name: string) => name.slice(name.lastIndexOf('.') + 1);
export const searchKey = (name: string) =>
  name
    .trim()
    .toLowerCase()
    .replace(/[._\s-]+/g, ' ');

function branch(name: string, props?: GraphNodePayload['properties']): TagBranch {
  const title = typeof props?.title === 'string' ? props.title : '';
  return {
    name,
    label: title || humanizeType(leaf(name)),
    search: searchKey(title ? name + ' ' + title : name),
    full: typeof props?.full === 'string' ? props.full : undefined,
    entityId: typeof props?.entity_id === 'string' ? props.entity_id : undefined,
    system: !!props?.system,
    title,
    color: typeof props?.color === 'string' ? props.color : null,
    iconKey: typeof props?.icon_key === 'string' ? props.icon_key : null,
    status: typeof props?.status === 'string' ? (props.status as TagStatus) : null,
    parent: '',
    children: [],
    description: typeof props?.description === 'string' ? props.description : '',
    events: Number(props?.observed_count || 0),
    place: Infinity,
    items: new Set(),
    counts: new Map(),
    descendants: new Map(),
  };
}

export type Definition = Partial<
  Pick<ITag, 'title' | 'description' | 'color' | 'status' | 'icon_key' | 'system'> & { id: string | null }
>;

/** The definitions and their implied parents own the tree. The graph supplies only what is on them: `type`, or all. */
export function indexTagTree(
  root: string,
  rows: { name: string; depth: number }[],
  byName: ReadonlyMap<string, Definition>,
  snapshot?: GraphPayload | null,
  type?: string,
): TagIndex {
  function definition(name: string) {
    const row = byName.get(name);
    return branch(
      name,
      row && {
        entity_id: row.id,
        title: row.title,
        description: row.description,
        color: row.color,
        status: row.status,
        icon_key: row.icon_key,
        system: row.system,
      },
    );
  }
  const center = definition(root);
  center.name = '';
  const tags = new Map([['', center]]);
  for (const { name, depth } of rows) {
    const tag = definition(name);
    if (depth) tag.parent = name.slice(0, name.lastIndexOf('.'));
    tags.set(name, tag);
  }
  return indexBranches(tags, snapshot ?? {}, { root, type });
}

export const indexStreamInboxTags = (...[root, rows, byName, snapshot]: Parameters<typeof indexTagTree>) =>
  indexTagTree(root, rows, byName, snapshot, 'flow_message');

// Tag IDs in this projection are canonical paths, even for observed and implied tags.
export function indexTags(payload: GraphPayload) {
  return indexBranches(new Map([['', branch('')]]), payload);
}

function indexBranches(tags: Map<string, TagBranch>, payload: GraphPayload, own?: { root: string; type?: string }) {
  const root = tags.get('')!;
  const peers = new Map<string, TagBranch[]>();
  const items = new Map<string, GraphNodePayload>();
  for (const node of payload.nodes ?? []) {
    if (node.type === 'tag') {
      if (!own) tags.set(node.id, branch(node.id, node.properties));
    } else if (!own?.type || node.type === own.type) {
      items.set(itemKey(node), node);
    }
  }
  for (const { from, to, kind } of payload.edges ?? []) {
    const target = to.id === own?.root ? root : tags.get(to.id);
    if (!target) continue;
    if (kind === 'child' && !own) target.parent = from.id;
    if (kind === 'bound') {
      const item = items.get(itemKey(from));
      if (item) target.items.add(item);
    }
  }
  for (const tag of tags.values()) {
    if (tag === root) continue;
    tags.get(tag.parent)?.children.push(tag);
    const key = leaf(tag.name);
    if (!peers.has(key)) peers.set(key, []);
    peers.get(key)!.push(tag);
  }

  Array.from(items.values(), (item) => item.properties?.statement_doc as StatementDoc | undefined)
    .flatMap((doc) => (doc?.blocks?.length ? doc : []))
    .sort((a, b) => a.heading.localeCompare(b.heading))
    .flatMap((doc) => doc.blocks)
    .forEach((block, place) => {
      const tag = tags.get(block.tag);
      if (tag) tag.place = Math.min(tag.place, place);
    });

  // Merge children before counting. An item tagged at several levels counts once per branch.
  function collect(tag: TagBranch) {
    for (const child of tag.children) {
      collect(child);
      tag.events += child.events;
      tag.place = Math.min(tag.place, child.place);
      for (const type of ['tag', ...child.counts.keys()]) {
        tag.descendants.set(type, subtagCount(tag, type) + 1 + subtagCount(child, type));
      }
      for (const item of child.items) tag.items.add(item);
    }
    for (const item of tag.items) tag.counts.set(shownType(item), (tag.counts.get(shownType(item)) ?? 0) + 1);
  }
  collect(root);
  // The stored type too: with every tagged doc shown as Statements, Documents still has its (empty) filter.
  const types = new Set([...root.counts.keys(), ...Array.from(root.items, (item) => item.type)]);
  return { tags, peers, items, types: ['tag', ...Array.from(types).sort()] };
}

export type TagIndex = ReturnType<typeof indexTags>;

/** Every tag a row has: its own, and those its statements are about. */
export const rowTags = (row: { tags?: unknown; statement_doc?: Partial<StatementDoc> }): string[] =>
  toTags([...toTags(row.tags), ...toTags(row.statement_doc?.blocks?.map((block) => block.tag))]);

/**
 * Whether a row that just changed makes the snapshot wrong: it has other tags now, says something else in its
 * statements, or is gone (`row` is absent). Rows change all the time; most changes say nothing about tags.
 * A snapshot of what is under `root` says nothing about a row's other tags.
 */
export function outdates(index: TagIndex | undefined, at: GraphEndpoint, row?: object, root = ''): boolean {
  if (at.type === 'tag') return true;
  const known = index?.items.get(itemKey(at))?.properties;
  if (!row) return !!known;
  const { statement_doc } = row as { statement_doc?: StatementDoc };
  const doc = statement_doc?.blocks?.length ? statement_doc : undefined;
  const now = new Set(rowTags(row).filter((tag) => !root || tagIsWithin(tag, root)));
  const then = new Set(Array.isArray(known?.tags) ? known.tags : []);
  if (now.size !== then.size || [...now].some((tag) => !then.has(tag))) return true;
  return now.size > 0 && JSON.stringify(doc) !== JSON.stringify(known?.statement_doc);
}

export function subtagCount(tag: TagBranch, type = '') {
  return tag.descendants.get(type || 'tag') ?? 0;
}

export function itemCount(tag: TagBranch, type: string) {
  if (type === 'tag') return subtagCount(tag);
  return type ? (tag.counts.get(type) ?? 0) : tag.items.size;
}

/** The tags under `tag`. Those the sort leaves equal follow the doc's order, except at the top: no one doc orders it. */
export function tagList(tag: TagBranch, type: string, sort: string) {
  const count = (t: TagBranch) => itemCount(t, type);
  const byPlace = (a: TagBranch, b: TagBranch) => (tag.name && a.place !== b.place ? a.place - b.place : 0);
  return tag.children
    .filter((child) => !type || type === 'tag' || count(child))
    .sort((a, b) => {
      const byLabel = a.label.localeCompare(b.label);
      if (sort === 'name') return byLabel;
      const byChildren = subtagCount(b, type) - subtagCount(a, type);
      if (sort === 'items') return count(b) - count(a) || byPlace(a, b) || byChildren || byLabel;
      return byChildren || byPlace(a, b) || byLabel;
    });
}

export type StatementCounts = Record<LwBasis | 'unmarked', number>;
type StatementDoc = { heading: string; blocks: ({ tag: string } & StatementCounts)[] };

/**
 * What a statements doc says at `tag`: its heading, and the statements of its blocks there, by state. `inBlock` is
 * false when only the doc itself carries the tag: then every statement counts, and there is no block to open it at.
 */
export function statementsAt(item: GraphNodePayload, tag: string) {
  const doc = item.properties?.statement_doc as StatementDoc | undefined;
  if (!doc?.blocks?.length) return null;
  const here = tag ? doc.blocks.filter((block) => tagIsWithin(block.tag, tag)) : [];
  const counts: StatementCounts = { stated: 0, proven: 0, proposed: 0, unmarked: 0 };
  for (const block of here.length ? here : doc.blocks) {
    for (const key in counts) counts[key as keyof StatementCounts] += block[key as keyof StatementCounts];
  }
  return { heading: doc.heading, counts, inBlock: here.length > 0 };
}

/** Whether a doc of the project has a block with the tag or under it (all tags: any block). */
export function hasBlocks(tag: TagBranch, projectId: string | undefined) {
  for (const item of tag.items) {
    if (item.properties?.project_id !== projectId) continue;
    const doc = item.properties?.statement_doc as StatementDoc | undefined;
    if (doc?.blocks?.length && (!tag.name || doc.blocks.some((block) => tagIsWithin(block.tag, tag.name)))) return true;
  }
  return false;
}

export function pageOf<T>(list: T[], requested: string | undefined, size: number) {
  const last = Math.max(1, Math.ceil(list.length / size));
  const page = Math.min(last, Math.max(1, parseInt(requested ?? '', 10) || 1));
  const start = (page - 1) * size;
  return { page, last, start, total: list.length, rows: list.slice(start, start + size) };
}

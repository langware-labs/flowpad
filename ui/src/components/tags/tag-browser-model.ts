import type { GraphEndpoint, GraphNodePayload, GraphPayload } from '../graph-view/graph/loadDepGraph';
import { humanizeType } from '@src/utils/humanize';

export type TagBranch = {
  name: string;
  label: string;
  search: string;
  description: string;
  events: number;
  parent: string;
  children: TagBranch[];
  items: Set<GraphNodePayload>;
  counts: Map<string, number>;
  descendants: Map<string, number>;
};

export const itemKey = ({ type, id }: GraphEndpoint) => `${type}-${id}`;
export const leaf = (name: string) => name.slice(name.lastIndexOf('.') + 1);
export const searchKey = (name: string) =>
  name
    .trim()
    .toLowerCase()
    .replace(/[._\s-]+/g, ' ');

function branch(name: string, props?: GraphNodePayload['properties']): TagBranch {
  return {
    name,
    label: humanizeType(leaf(name)),
    search: searchKey(name),
    parent: '',
    children: [],
    description: typeof props?.description === 'string' ? props.description : '',
    events: Number(props?.observed_count || 0),
    items: new Set(),
    counts: new Map(),
    descendants: new Map(),
  };
}

// Tag IDs in this projection are canonical paths, even for observed and implied tags.
export function indexTags(payload: GraphPayload) {
  const root = branch('');
  const tags = new Map([['', root]]);
  const peers = new Map<string, TagBranch[]>();
  const items = new Map<string, GraphNodePayload>();
  for (const node of payload.nodes ?? []) {
    if (node.type !== 'tag') {
      items.set(itemKey(node), node);
      continue;
    }
    const tag = branch(node.id, node.properties);
    tags.set(node.id, tag);
    const key = leaf(node.id);
    if (!peers.has(key)) peers.set(key, []);
    peers.get(key)!.push(tag);
  }
  for (const { from, to, kind } of payload.edges ?? []) {
    const target = tags.get(to.id);
    if (!target) continue;
    if (kind === 'child') target.parent = from.id;
    if (kind === 'bound') {
      const item = items.get(itemKey(from));
      if (item) target.items.add(item);
    }
  }
  for (const tag of tags.values()) {
    if (tag !== root) tags.get(tag.parent)?.children.push(tag);
  }

  // Merge children before counting. An item tagged at several levels counts once per branch.
  function collect(tag: TagBranch) {
    for (const child of tag.children) {
      collect(child);
      tag.events += child.events;
      for (const type of ['tag', ...child.counts.keys()]) {
        tag.descendants.set(type, subtagCount(tag, type) + 1 + subtagCount(child, type));
      }
      for (const item of child.items) tag.items.add(item);
    }
    for (const { type } of tag.items) tag.counts.set(type, (tag.counts.get(type) ?? 0) + 1);
  }
  collect(root);
  return { tags, peers, types: ['tag', ...Array.from(root.counts.keys()).sort()] };
}

export type TagIndex = ReturnType<typeof indexTags>;

export function subtagCount(tag: TagBranch, type = '') {
  return tag.descendants.get(type || 'tag') ?? 0;
}

export function itemCount(tag: TagBranch, type: string) {
  if (type === 'tag') return subtagCount(tag);
  return type ? (tag.counts.get(type) ?? 0) : tag.items.size;
}

export function tagList(tag: TagBranch, type: string, sort: string) {
  const count = (t: TagBranch) => itemCount(t, type);
  return tag.children
    .filter((child) => !type || type === 'tag' || count(child))
    .sort((a, b) => {
      if (sort === 'items' && count(a) !== count(b)) return count(b) - count(a);
      if (sort === 'name') return a.label.localeCompare(b.label);
      const byChildren = subtagCount(b, type) - subtagCount(a, type);
      return byChildren || a.label.localeCompare(b.label);
    });
}

export function pageOf<T>(list: T[], requested: string | undefined, size: number) {
  const last = Math.max(1, Math.ceil(list.length / size));
  const page = Math.min(last, Math.max(1, parseInt(requested ?? '', 10) || 1));
  const start = (page - 1) * size;
  return { page, last, start, total: list.length, rows: list.slice(start, start + size) };
}

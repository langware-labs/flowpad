import {
  NAMESPACE_SEGMENT_PATTERN,
  RESERVED_TAG_ROOTS,
  tagAncestors,
  tagIsWithin,
  tagTree,
  tagTreeRows,
  toTag,
  type TagNode,
} from '@sdk';

/**
 * `tag` can be picked, `path` only shows where the next rows are, `new` is made by picking it. `add` is a place for a
 * new tag, under `parent`: it is under the tag `name` when that is its parent, else beside it.
 */
export type QuickTagRow =
  | { kind: 'tag' | 'path' | 'new'; name: string; depth: number }
  | { kind: 'add'; name: string; parent: string; depth: number }
  | { kind: 'line' };

export interface QuickTagList {
  rows: QuickTagRow[];
  /** What Enter takes for the typed text; null = nothing typed, or nothing to take. */
  first: string | null;
  /** Matches that are not in `rows`. */
  more: number;
}

const MAX_MATCHES = 8;

/** `name` and the levels above it, broadest first, down from `root`. */
const levels = (name: string, root: string) =>
  tagAncestors(name, true).filter((level) => level !== root && (!root || tagIsWithin(level, root)));

const parentOf = (name: string) => name.split('.').slice(0, -1).join('.');

/** No new tag goes under a name only Flowpad may use. */
const canHold = (parent: string) => !RESERVED_TAG_ROOTS.has(parent.split('.')[0]);

/** `--acme--` on its own says whose the tags under it are; it is not a tag. */
const isTag = (name: string) => !NAMESPACE_SEGMENT_PATTERN.test(name);

/** How well `name` answers `typed`: its last part is it, starts with it, holds it, or only its path does. */
function distance(name: string, typed: string): number {
  const leaf = name.split('.').at(-1)!;
  if (leaf === typed || name === typed) return 0;
  return leaf.startsWith(typed) ? 1 : leaf.includes(typed) ? 2 : 3;
}

/** `keep` as a tree under `root`; a level that is not in `pick` only shows the way. */
function outline(keep: string[], root: string, pick: ReadonlySet<string>, order?: (name: string) => number) {
  return tagTreeRows(keep, root, order).map(
    (row): QuickTagRow => ({ ...row, kind: pick.has(row.name) ? 'tag' : 'path' }),
  );
}

/** `rows` with a place for a new tag right under the last of `path`, and one beside each level of it. */
function withPlaces(rows: QuickTagRow[], path: string[]): QuickTagRow[] {
  const all = [...rows];
  const put = (after: (name: string) => boolean, name: string, parent: string, depth: number) => {
    if (!isTag(name) || !canHold(parent)) return;
    const at = all.map((row) => row.kind !== 'line' && after(row.name)).lastIndexOf(true) + 1;
    all.splice(at, 0, { kind: 'add', name, parent, depth });
    // What is left of the top level is no part of the tag's own branch.
    if (depth === 0 && at + 1 < all.length) all.splice(at + 1, 0, { kind: 'line' });
  };
  const value = path.at(-1)!;
  put((name) => name === value, value, value, path.length);
  for (let depth = path.length - 1; depth >= 0; depth--) {
    const level = path[depth];
    put((name) => tagIsWithin(name, level), level, parentOf(level), depth);
  }
  return all;
}

/**
 * The rows of the quick tag menu.
 *
 * Nothing typed: the tags around `value` (what is above it, what is beside each of those, and what is right under
 * it), its own branch first, with the places for a new one; or, with no value, the top level with the most used
 * first. Typed: the tags that match, then the typed name at each place it can go, from under `value` up to the top;
 * with a place chosen (`into`, the tag it goes under), only there.
 *
 * `root` is the branch this place picks from; a value from outside it is shown in the whole tree.
 */
export function quickTagRows({
  tags,
  root = '',
  value,
  others = [],
  text = '',
  into = null,
}: {
  tags: Pick<TagNode, 'name' | 'count' | 'system'>[];
  root?: string;
  value?: string | null;
  /** Tags the thing has besides `value`: shown, not to be picked again. */
  others?: string[];
  text?: string;
  into?: string | null;
}): QuickTagList {
  const top = value && root && !tagIsWithin(value, root) ? '' : root;
  // Flowpad's own event names are tags too: they show where they are used, or where their branch is the one picked from.
  const offered = tags.filter((tag) => (top ? tagIsWithin(tag.name, top) : !tag.system || tag.count > 0));
  const used = new Map<string, number>();
  for (const { name, count } of offered) {
    for (const level of levels(name, top)) used.set(level, (used.get(level) ?? 0) + count);
  }
  const names = new Set([...used.keys(), ...(value ? levels(value, top) : [])]);
  const mostUsed = (a: string, b: string) => (used.get(b) ?? 0) - (used.get(a) ?? 0) || a.localeCompare(b);

  if (!text.trim()) {
    const tree = tagTree([...names]);
    if (value) {
      const path = levels(value, top);
      // In a branch of its own (a message's), the branch is the top: what is beside the first level shows too.
      const near = [...path, ...(top ? [top, ...path] : path).flatMap((level) => tree[level] ?? [])];
      const own = (name: string) => (tagIsWithin(value, name) ? 0 : 1);
      const rows = outline(near, top, new Set([...names].filter(isTag)), own);
      return { rows: withPlaces(rows, path), first: null, more: 0 };
    }
    const rows = (tree[top] ?? [])
      .filter(isTag)
      .sort(mostUsed)
      .map((name) => ({ kind: 'tag' as const, name, depth: 0 }));
    return { rows, first: null, more: 0 };
  }

  const written = toTag(text);
  if (!written) return { rows: [], first: null, more: 0 };
  const underTop = !!top && written.startsWith(`${top}.`);
  const typed = underTop ? written.slice(top.length + 1) : written;
  if (into !== null) {
    const name = into ? `${into}.${typed}` : typed;
    const rows = outline([name], top, new Set([name]));
    if (!names.has(name)) rows.splice(-1, 1, { kind: 'new', name, depth: rows.length - 1 });
    return { rows, first: others.includes(name) ? null : name, more: 0 };
  }
  const below = (name: string) => (top ? name.slice(top.length + 1) : name);
  const near = (name: string) => distance(below(name), typed);
  const all = [...names]
    .filter((name) => isTag(name) && below(name).includes(typed))
    .sort((a, b) => near(a) - near(b) || mostUsed(a, b));
  const matches = all.slice(0, MAX_MATCHES);
  const best = (name: string) => matches.findIndex((match) => tagIsWithin(match, name));
  const rows = outline(matches, top, new Set(matches), best);

  const parents = value ? [...levels(value, top).reverse(), top] : [top];
  // A path written in full (`sales.pricing`) says where it goes.
  const head = typed.split('.')[0];
  const inFull = underTop || (head !== typed && [...names].some((name) => below(name).split('.')[0] === head));
  const places = (inFull ? [top] : parents)
    .map((parent) => ({ parent, name: parent ? `${parent}.${typed}` : typed }))
    .filter(({ name }) => !names.has(name) && canHold(name));
  if (places.length) {
    if (rows.length) rows.push({ kind: 'line' });
    const depth = (name: string) => levels(name, top).length;
    if (places[0].parent) {
      levels(places[0].parent, top).forEach((name, at) => rows.push({ kind: 'path', name, depth: at }));
    }
    for (const { parent, name } of places) rows.push({ kind: 'new', name, depth: parent ? depth(parent) : 0 });
  }
  const first = [...matches, ...places.map(({ name }) => name)].find((name) => !others.includes(name)) ?? null;
  return { rows, first, more: all.length - matches.length };
}

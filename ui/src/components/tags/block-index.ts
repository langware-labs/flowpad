import { tagIsWithin } from '@sdk/tags/grammar';
import type { LwBasis } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';
import { leaf } from './tag-browser-model';

/** One statements block of a project and the doc it is in (`PlacedBlockSpec`). */
export type PlacedBlock = {
  doc_id: string;
  doc_title: string;
  block: { tag: string; depends_on: string[]; statements: { text: string; basis?: LwBasis | null }[] };
};

export type BlockIndex = {
  /** By tag. Two docs with a block of the same tag: the first is the one shown (`flow tag check` reports it). */
  blocks: Map<string, PlacedBlock>;
  /** The blocks that depend on a tag, A to Z, whether or not a block has it. */
  users: Map<string, string[]>;
  /** Tags some block depends on that no block and no doc of the project has. */
  missing: Set<string>;
  docs: Set<string>;
};

const byName = (a: string, b: string) => leaf(a).localeCompare(leaf(b)) || a.localeCompare(b);

/** From what `GET /api/v1/tags/blocks` answers. */
export function indexBlocks(placed: PlacedBlock[], missing: string[] = []): BlockIndex {
  const index: BlockIndex = { blocks: new Map(), users: new Map(), missing: new Set(missing), docs: new Set() };
  for (const one of placed) {
    index.docs.add(one.doc_id);
    if (index.blocks.has(one.block.tag)) continue;
    index.blocks.set(one.block.tag, one);
    for (const dep of new Set(one.block.depends_on)) {
      const users = index.users.get(dep);
      if (users) users.push(one.block.tag);
      else index.users.set(dep, [one.block.tag]);
    }
  }
  for (const users of index.users.values()) users.sort(byName);
  return index;
}

export const usersOf = (index: BlockIndex | undefined, tag: string): string[] => index?.users.get(tag) ?? [];

/** Every block that depends on `tag`, also through other blocks: `tag` depending on one of them would be a loop. */
export function reachedFrom(index: BlockIndex | undefined, tag: string): Set<string> {
  const found = new Set<string>();
  const follow = [tag];
  while (follow.length) {
    for (const user of usersOf(index, follow.pop()!)) {
      if (found.has(user)) continue;
      found.add(user);
      follow.push(user);
    }
  }
  return found;
}

type BlockSort = 'used' | 'name';

function sortBlocks(index: BlockIndex, tags: string[], sort: BlockSort): string[] {
  const used = (tag: string) => usersOf(index, tag).length;
  return [...tags].sort((a, b) => (sort === 'used' && used(b) - used(a)) || byName(a, b));
}

/**
 * The blocks at or under `root` (`''`: all of them), and the ones of them to start from: they depend on nothing
 * there. Blocks that only depend on each other have no such start, so one of them stands for the loop.
 */
export function blocksUnder(index: BlockIndex, root: string, sort: BlockSort) {
  const all = [...index.blocks.keys()].filter((tag) => !root || tagIsWithin(tag, root));
  const here = new Set(all);
  const base = all.filter((tag) => !index.blocks.get(tag)!.block.depends_on.some((dep) => here.has(dep)));
  const reached = new Set(base.flatMap((tag) => [tag, ...reachedFrom(index, tag)]));
  for (const tag of sortBlocks(index, all, 'used')) {
    if (reached.has(tag)) continue;
    base.push(tag);
    for (const user of [tag, ...reachedFrom(index, tag)]) reached.add(user);
  }
  const docs = new Set<string>();
  let statements = 0;
  for (const tag of all) {
    const placed = index.blocks.get(tag)!;
    docs.add(placed.doc_id);
    statements += placed.block.statements.length;
  }
  return { all, base: sortBlocks(index, base, sort), docs: docs.size, statements };
}

/** The tag one level up; `''` for a tag of one part. */
export const blockArea = (tag: string) => tag.slice(0, Math.max(0, tag.lastIndexOf('.')));

/** `tag` as it is named beside `self`: without the part the two share, when they sit side by side. */
export const tagBeside = (tag: string, self: string) => (blockArea(tag) === blockArea(self) ? leaf(tag) : tag);

/** What a `depends_on` tag leads to. Until the project's blocks are read, nothing is said to be missing. */
export function linkKind(index: BlockIndex | undefined, tag: string): 'block' | 'elsewhere' | 'missing' {
  if (!index || index.blocks.has(tag)) return 'block';
  return index.missing.has(tag) ? 'missing' : 'elsewhere';
}

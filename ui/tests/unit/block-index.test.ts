import { describe, expect, it } from 'vitest';
import {
  blocksUnder,
  indexBlocks,
  linkKind,
  reachedFrom,
  tagBeside,
  usersOf,
  type PlacedBlock,
} from '@src/components/tags/block-index';

const placed = (tag: string, depends_on: string[] = [], doc_id = 'one'): PlacedBlock => ({
  doc_id,
  doc_title: 'Doc',
  block: { tag, depends_on, statements: [{ text: 'A rule.', basis: 'stated' }] },
});

describe('the blocks of a project', () => {
  const blocks = [
    placed('data.truth'),
    placed('data.shapes'),
    placed('data.assets', ['data.truth', 'data.shapes', 'data.gone', 'spec', '--other--.x']),
    placed('data.datasets', ['data.assets'], 'two'),
    placed('kinds.id', ['data.truth']),
    placed('data.truth', ['data.datasets'], 'three'), // the same tag in another doc
  ];
  const index = indexBlocks(blocks, ['data.gone']);

  it('knows what a block depends on and what uses it', () => {
    expect(usersOf(index, 'data.truth')).toEqual(['data.assets', 'kinds.id']);
    expect(usersOf(index, 'data.gone')).toEqual(['data.assets']);
    expect(usersOf(index, 'data.datasets')).toEqual([]); // the first block of a tag is the one shown
  });

  it('finds what would make a loop, also through other blocks', () => {
    expect([...reachedFrom(index, 'data.truth')].sort()).toEqual(['data.assets', 'data.datasets', 'kinds.id']);
    expect(reachedFrom(index, 'data.datasets').size).toBe(0);
    expect(reachedFrom(undefined, 'data.truth').size).toBe(0);
  });

  it('starts an area from the blocks that depend on nothing in it', () => {
    expect(blocksUnder(index, '', 'used')).toMatchObject({ base: ['data.truth', 'data.shapes'], docs: 2 });
    expect(blocksUnder(index, '', 'name').base).toEqual(['data.shapes', 'data.truth']);
    expect(blocksUnder(index, 'kinds', 'used')).toEqual({
      all: ['kinds.id'],
      base: ['kinds.id'],
      docs: 1,
      statements: 1,
    });
    expect(blocksUnder(index, 'dat', 'used').all).toEqual([]);
  });

  it('lists blocks that only depend on each other through one of them', () => {
    const loop = indexBlocks([placed('a.one', ['a.two']), placed('a.two', ['a.one']), placed('a.three', ['a.two'])]);
    expect(blocksUnder(loop, '', 'used').base).toEqual(['a.two']);
    expect([...reachedFrom(loop, 'a.one')].sort()).toEqual(['a.one', 'a.three', 'a.two']);
  });

  it('says where a link leads, and calls nothing missing before the blocks are read', () => {
    const kinds = ['data.truth', 'data.gone', 'spec', '--other--.x'].map((tag) => linkKind(index, tag));
    expect(kinds).toEqual(['block', 'missing', 'elsewhere', 'elsewhere']);
    expect(linkKind(undefined, 'data.gone')).toBe('block');
  });

  it('names a block beside another without the part they share', () => {
    expect(tagBeside('data.truth', 'data.assets')).toBe('truth');
    expect(tagBeside('kinds.id', 'data.assets')).toBe('kinds.id');
    expect(tagBeside('truth', 'assets')).toBe('truth');
  });
});

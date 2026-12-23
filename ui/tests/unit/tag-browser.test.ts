import { describe, expect, it } from 'vitest';
import { indexTags, itemCount, pageOf, subtagCount, tagList } from '@src/components/tags/tag-browser-model';

const tag = (id: string) => ({ type: 'tag', id });
const child = (parent: string, name: string) => ({ kind: 'child', from: tag(parent), to: tag(name) });
const bound = (type: string, name: string) => ({ kind: 'bound', from: { type, id: 'one' }, to: tag(name) });

describe('tag browser', () => {
  const { tags, peers } = indexTags({
    nodes: [
      ...['inbox', 'inbox.mail', 'inbox.mail.open', 'ingest', 'ingest.mail'].map(tag),
      { type: 'file', id: 'one', properties: { tags: { 'inbox.mail': [7] } } },
      { type: 'skill', id: 'one' },
    ],
    edges: [
      child('inbox', 'inbox.mail'),
      child('inbox.mail', 'inbox.mail.open'),
      child('ingest', 'ingest.mail'),
      bound('file', 'inbox.mail'),
      bound('file', 'inbox.mail.open'),
      bound('skill', 'ingest.mail'),
    ],
  });
  const root = tags.get('')!;

  it('distinguishes identical leaf names and keeps their worlds separate', () => {
    expect(peers.get('mail')?.map((t) => t.parent)).toEqual(['inbox', 'ingest']);
    expect(itemCount(tags.get('inbox.mail')!, 'skill')).toBe(0);
    expect(itemCount(tags.get('ingest.mail')!, 'skill')).toBe(1);
  });

  it('counts an item once per ancestor, and keeps equal IDs of different types', () => {
    expect(itemCount(root, '')).toBe(2);
    expect(itemCount(root, 'file')).toBe(1);
    expect(subtagCount(root)).toBe(5);
    expect(subtagCount(root, 'file')).toBe(3);
    expect(tagList(root, 'file', 'items').map((t) => t.name)).toEqual(['inbox']);
  });

  it('keeps empty and stale page links in range', () => {
    expect(pageOf([], '3', 5)).toMatchObject({ page: 1, rows: [] });
    expect(pageOf(root.children, '3', 1)).toMatchObject({ page: 2, rows: [tags.get('ingest')] });
  });
});

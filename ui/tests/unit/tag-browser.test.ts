import { describe, expect, it } from 'vitest';
import {
  indexStreamInboxTags,
  indexTags,
  itemCount,
  outdates,
  pageOf,
  statementsAt,
  subtagCount,
  tagList,
} from '@src/components/tags/tag-browser-model';

const tag = (id: string) => ({ type: 'tag', id });
const child = (parent: string, name: string) => ({ kind: 'child', from: tag(parent), to: tag(name) });
const bound = (type: string, name: string) => ({ kind: 'bound', from: { type, id: 'one' }, to: tag(name) });

describe('tag browser', () => {
  const { tags, peers } = indexTags({
    nodes: [
      ...['incoming', 'incoming.mail', 'incoming.mail.open', 'ingest', 'ingest.mail'].map(tag),
      { type: 'file', id: 'one', properties: { tags: { 'incoming.mail': [7] } } },
      { type: 'skill', id: 'one' },
    ],
    edges: [
      child('incoming', 'incoming.mail'),
      child('incoming.mail', 'incoming.mail.open'),
      child('ingest', 'ingest.mail'),
      bound('file', 'incoming.mail'),
      bound('file', 'incoming.mail.open'),
      bound('skill', 'ingest.mail'),
    ],
  });
  const root = tags.get('')!;

  it('distinguishes identical leaf names and keeps their worlds separate', () => {
    expect(peers.get('mail')?.map((t) => t.parent)).toEqual(['incoming', 'ingest']);
    expect(itemCount(tags.get('incoming.mail')!, 'skill')).toBe(0);
    expect(itemCount(tags.get('ingest.mail')!, 'skill')).toBe(1);
  });

  it('counts an item once per ancestor, and keeps equal IDs of different types', () => {
    expect(itemCount(root, '')).toBe(2);
    expect(itemCount(root, 'file')).toBe(1);
    expect(subtagCount(root)).toBe(5);
    expect(subtagCount(root, 'file')).toBe(3);
    expect(tagList(root, 'file', 'items').map((t) => t.name)).toEqual(['incoming']);
  });

  it('roots the Stream Inbox at the configured path and counts distinct messages under active definitions', () => {
    const scope = 'work.queue';
    const rows = [
      { name: 'work.queue.billing', depth: 0 },
      { name: 'work.queue.billing.refund', depth: 1 },
      { name: 'work.queue.empty', depth: 0 },
    ];
    const definitions = new Map([
      ['work.queue.billing.refund', { title: 'Cash back', color: '#22c55e', icon_key: 'Banknote' }],
      ['work.queue.empty', { title: 'Waiting' }],
    ]);
    const direct = { type: 'flow_message', id: 'direct' };
    const { tags } = indexStreamInboxTags(scope, rows, definitions, {
      nodes: [
        tag('work.queues'),
        tag('work.queue.retired'),
        { type: 'flow_message', id: 'one' },
        direct,
        { type: 'file', id: 'one' },
      ],
      edges: [
        child(scope, 'work.queue.billing'),
        bound('flow_message', 'work.queue.billing'),
        bound('flow_message', 'work.queue.billing.refund'),
        bound('file', 'work.queue.empty'),
        { kind: 'bound', from: direct, to: tag(scope) },
      ],
    });
    expect([...tags.keys()]).toEqual(['', ...rows.map((row) => row.name)]);
    expect(tags.get('')!.label).toBe('Queue');
    expect(tags.get('work.queue.billing.refund')).toMatchObject({
      parent: 'work.queue.billing',
      label: 'Cash back',
      color: '#22c55e',
      iconKey: 'Banknote',
    });
    expect([...tags.values()].map((t) => t.items.size)).toEqual([2, 1, 1, 0]);
  });

  it('keeps empty and stale page links in range', () => {
    expect(pageOf([], '3', 5)).toMatchObject({ page: 1, rows: [] });
    expect(pageOf(root.children, '3', 1)).toMatchObject({ page: 2, rows: [tags.get('ingest')] });
  });

  it('counts and filters a document with statements as Statements, once per tag', () => {
    const doc = {
      type: 'markdown',
      id: 'rules',
      properties: {
        shown_as: 'statement_doc',
        statement_doc: {
          heading: 'The rules',
          blocks: [
            { tag: 'spec.shape', stated: 3, proven: 0, proposed: 0, unmarked: 0 },
            { tag: 'spec.shape.kinds', stated: 0, proven: 0, proposed: 23, unmarked: 0 },
          ],
        },
      },
    };
    const { tags, types } = indexTags({
      nodes: [...['spec', 'spec.shape', 'spec.shape.kinds'].map(tag), doc, { type: 'markdown', id: 'notes' }],
      edges: [
        child('spec', 'spec.shape'),
        child('spec.shape', 'spec.shape.kinds'),
        ...['spec.shape', 'spec.shape.kinds'].map((to) => ({ kind: 'bound', from: doc, to: tag(to) })),
        { kind: 'bound', from: { type: 'markdown', id: 'notes' }, to: tag('spec') },
      ],
    });
    expect(types).toEqual(['tag', 'markdown', 'statement_doc']);
    expect(['markdown', 'statement_doc', ''].map((type) => itemCount(tags.get('spec')!, type))).toEqual([1, 1, 2]);

    // What the doc says HERE: the blocks at the tag or under it; the whole doc where only the doc carries the tag.
    const mixed = { stated: 3, proven: 0, proposed: 23, unmarked: 0 };
    expect(statementsAt(doc, 'spec')).toEqual({ heading: 'The rules', counts: mixed, inBlock: true });
    expect(statementsAt(doc, 'spec.shape.kinds')).toMatchObject({ counts: { stated: 0, proposed: 23 }, inBlock: true });
    expect(statementsAt(doc, 'elsewhere')).toMatchObject({ counts: mixed, inBlock: false });
    expect(statementsAt({ type: 'markdown', id: 'notes' }, 'spec')).toBeNull();
  });

  it('lists the tags of a doc in its order when the counts are equal; the top level stays A–Z', () => {
    const blocks = ['b.name', 'b.find.first', 'b.attach', 'a.x'].map((tag) => ({ tag }));
    const doc = { type: 'markdown', id: 'rules', properties: { statement_doc: { heading: 'The rules', blocks } } };
    const names = ['b', 'a', 'a.x', 'b.attach', 'b.find', 'b.find.first', 'b.name', 'b.about'];
    const { tags } = indexTags({
      nodes: [...names.map(tag), doc],
      edges: [
        ...names.filter((n) => n.includes('.')).map((n) => child(n.slice(0, n.lastIndexOf('.')), n)),
        ...names.filter((n) => !n.includes('.')).map((n) => child('', n)),
        ...[...blocks.map((block) => block.tag), 'b.about'].map((to) => ({ kind: 'bound', from: doc, to: tag(to) })),
      ],
    });
    const listed = (name: string, sort: string) => tagList(tags.get(name)!, '', sort).map((t) => t.name);
    expect(listed('b', 'items')).toEqual(['b.name', 'b.find', 'b.attach', 'b.about']);
    expect(listed('b', 'name')).toEqual(['b.about', 'b.attach', 'b.find', 'b.name']);
    expect(listed('', 'name')).toEqual(['a', 'b']);
  });

  it('keeps the Documents filter when every tagged document is shown as Statements', () => {
    const doc = { type: 'markdown', id: 'rules', properties: { shown_as: 'statement_doc' } };
    const { tags, types } = indexTags({
      nodes: [tag('spec'), doc],
      edges: [{ kind: 'bound', from: doc, to: tag('spec') }],
    });
    expect(types).toEqual(['tag', 'markdown', 'statement_doc']);
    expect(itemCount(tags.get('spec')!, 'markdown')).toBe(0);
  });

  it('is out of date only when a changed row says something else about tags', () => {
    const doc = { heading: 'Rules', blocks: [{ tag: 'a.b', stated: 1, proven: 0, proposed: 0, unmarked: 0 }] };
    const index = indexTags({
      nodes: [tag('a.b'), { type: 'markdown', id: 'one', properties: { tags: ['a.b'], statement_doc: doc } }],
      edges: [bound('markdown', 'a.b')],
    });
    const one = { type: 'markdown', id: 'one' };
    const none = { heading: '', blocks: [] };

    expect(outdates(index, one, { tags: ['a.b'], statement_doc: doc, body: 'edited' })).toBe(false);
    expect(outdates(index, { type: 'markdown', id: 'two' }, { statement_doc: none })).toBe(false);

    expect(outdates(index, one, { statement_doc: { ...doc, blocks: [{ ...doc.blocks[0], tag: 'a.c' }] } })).toBe(true);
    expect(outdates(index, one, { statement_doc: { ...doc, heading: 'New name' } })).toBe(true);
    expect(outdates(index, one, { statement_doc: none })).toBe(true);
    expect(outdates(index, one)).toBe(true); // deleted
    expect(outdates(undefined, { type: 'task', id: 'new' }, { tags: ['a.b'] })).toBe(true);
  });
});

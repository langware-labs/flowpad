// The Tag map: new tags that are only in the map, laid over the project's own.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { dataManager } from '@sdk';
import { Tag, type TagNode } from '@sdk/entities/tag';
import { approve, unapprove } from '@src/components/tags/map/approve';
import { dropTag, editTag, layMap, settle, today, type MapTag } from '@src/components/tags/map/tag-map';
import { VALUE_SCREENS } from '@src/components/value-viewer/ValueViewer';

const PROJECT = 'p1';
const id = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;
const doc = (n: number) => `markdown-${id(n)}`;
const own = (name: string, more: Partial<TagNode> = {}) =>
  ({ name, was: [], status: 'stated', title: null, description: `${name}, as the project says`, ...more }) as TagNode;
const node = (n: number, project = PROJECT) => ({
  type: 'markdown',
  id: id(n),
  label: `Doc ${n}`,
  properties: { project_id: project },
});
const on = (n: number, name: string) => ({
  kind: 'bound',
  from: { type: 'markdown', id: id(n) },
  to: { type: 'tag', id: name },
});

const TAGS: MapTag[] = [
  { name: 'debt', items: [] },
  { name: 'debt.missing', title: 'Missing', items: [] },
  { name: 'debt.missing.test', title: 'No test', items: [doc(1), doc(2)] },
  { name: 'debt.late', title: 'Late, said the map', items: [] },
];
const lay = (tags = TAGS, tree = [own('debt'), own('debt.late')], edges = [on(1, 'debt.late'), on(3, 'debt.late')]) =>
  layMap(
    { subject: 's', project: PROJECT, noun: 'documents', tags },
    tree,
    { nodes: [node(1), node(3), node(4, 'another')], edges: [...edges, on(4, 'debt.late')] },
    new Map([1, 2].map((n) => [doc(n), node(n)])),
  );

afterEach(() => vi.restoreAllMocks());

describe('the map over the project', () => {
  it('counts the things of new tags with those already tagged, once each, and none of another project', () => {
    const { root, index, statusOf, todo } = lay();
    expect(root).toBe('debt');
    const size = (name: string) => index.tags.get(name)!.items.size;
    expect([size(''), size('debt.missing'), size('debt.missing.test'), size('debt.late')]).toEqual([3, 2, 2, 2]);
    expect(['debt', 'debt.missing', 'debt.late', 'debt.nothing'].map(statusOf)).toEqual([
      'stated',
      'new',
      'stated',
      null,
    ]);
    expect(todo).toEqual(['debt.missing', 'debt.missing.test']);
    expect(index.tags.get('debt.late')!.description).toBe('debt.late, as the project says');
  });

  it('follows a tag the project renamed, and what is under it', () => {
    const tree = [own('debt'), own('debt.gap', { was: ['debt.missing'] })];
    expect(today(TAGS, tree).map(({ name }) => name)).toEqual(['debt', 'debt.gap', 'debt.gap.test', 'debt.late']);
  });

  it('knows which tags of the project move with a group: the top ones', () => {
    const { owned } = lay(TAGS, [own('debt.missing.test'), own('debt.late')]);
    expect(['debt', 'debt.missing', 'debt.late'].map(owned)).toEqual([
      ['debt.missing.test', 'debt.late'],
      ['debt.missing.test'],
      ['debt.late'],
    ]);
  });

  it('refuses a name that is on the map, in the project, or Flowpad’s own', () => {
    const { taken } = lay(TAGS, [own('debt'), own('sales')]);
    expect(['debt.missing', 'sales', 'message.x', 'debt.new'].map(taken)).toEqual(['map', 'project', 'reserved', null]);
    // A name of old means the tag that had it: only that one can have it back.
    const moved = lay(TAGS, [own('debt'), own('debt.late.gap', { was: ['debt.gap'] })]).taken;
    expect([moved('debt.gap'), moved('debt.gap.x'), moved('debt.gap', 'debt.late.gap')]).toEqual([
      'project',
      'project',
      null,
    ]);
  });
});

it('renames a new tag with the new ones under it, and drops only the one asked for', () => {
  const draft = { title: 'Gap ', description: '', color: null, iconKey: null };
  const next = editTag(TAGS, 'debt.missing', 'debt.gap', draft, (name) => name !== 'debt.late');
  expect(next.map(({ name }) => name)).toEqual(['debt', 'debt.gap', 'debt.gap.test', 'debt.late']);
  expect(next[1]).toMatchObject({ title: 'Gap', description: null });
  const names = dropTag(TAGS, 'debt.missing').map(({ name }) => name);
  expect(names).toEqual(['debt', 'debt.missing.test', 'debt.late']);
  // Dragged to another place, it says what it said.
  const moved = editTag(TAGS, 'debt.missing', 'debt.late.missing', null, () => true);
  expect(moved.slice(1, 3).map(({ name, title }) => [name, title])).toEqual([
    ['debt.late.missing', 'Missing'],
    ['debt.late.missing.test', 'No test'],
  ]);
  // What is under it stays, and its place is only the name.
  const { statusOf, mapOnly } = lay(dropTag(TAGS, 'debt.missing'));
  expect([statusOf('debt.missing'), mapOnly('debt.missing'), mapOnly('debt.late')]).toEqual([null, true, false]);
  // Its form puts it on the map again.
  const again = editTag(dropTag(TAGS, 'debt.missing'), 'debt.missing', 'debt.gap', draft, () => true);
  expect(again.map(({ name }) => name)).toEqual(['debt', 'debt.gap.test', 'debt.late', 'debt.gap']);
});

describe('approve', () => {
  it('saves the tags above first, writes each thing once with all its tags, and finishes one that was cut off', async () => {
    const said: string[] = [];
    vi.spyOn(Tag, 'edit').mockImplementation((name, patch) => {
      said.push(`${name} ${patch.status}`);
      return Promise.resolve() as never;
    });
    let broken = true;
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(
      (at) =>
        Promise.resolve({
          addTag: (...names: string[]) => {
            if (broken && at.id === id(2)) return Promise.reject(new Error('no space left'));
            said.push(`${at.id.slice(-1)} ${names.join()}`);
            return Promise.resolve();
          },
        }) as never,
    );
    const tags = [...TAGS, { name: 'debt.missing.doc', items: [doc(1)] }];
    const asked = ['debt.missing.test', 'debt.missing.doc'];
    const first = await approve(lay(tags), asked, PROJECT, () => undefined);
    expect(said).toEqual([
      'debt.missing stated',
      'debt.missing.test stated',
      'debt.missing.doc stated',
      '1 debt.missing.test,debt.missing.doc',
    ]);
    expect([...first.saved]).toEqual(['debt.missing', 'debt.missing.test', 'debt.missing.doc']);
    expect(first.failed.get('debt.missing.test')!.get(doc(2))).toBe('no space left');

    // The map keeps what was not done, and the next approval does only that.
    const rest = settle(tags, first);
    expect(rest.flatMap(({ items }) => items)).toEqual([doc(2)]);
    broken = false;
    said.length = 0;
    const saved = [...asked, 'debt.missing', 'debt', 'debt.late'].map((name) => own(name));
    const after = lay(rest, saved, [on(1, 'debt.missing.test'), on(1, 'debt.missing.doc')]);
    expect(after.todo).toEqual(['debt.missing.test']);
    const second = await approve(after, after.todo, PROJECT, () => undefined);
    expect(said).toEqual(['2 debt.missing.test']);
    const all = settle(rest, second);
    expect(all.flatMap(({ items }) => items)).toEqual([]);
    // What was approved here is remembered over both, and nothing about a tag the project had.
    expect(all.map(({ approved }) => approved)).toEqual([undefined, [], [doc(1), doc(2)], undefined, [doc(1)]]);
  });
});

describe('taking an approval back', () => {
  const tags: MapTag[] = [
    { name: 'debt', items: [] },
    { name: 'debt.gap', items: [], approved: [] },
    { name: 'debt.gap.test', items: [], approved: [doc(1), doc(2)] },
    { name: 'debt.gap.doc', items: [], approved: [doc(1)] },
  ];
  const has = (name: string, count: number) => own(name, { id: name, count });
  const project = [has('debt', 0), has('debt.gap', 0), has('debt.gap.test', 2), has('debt.gap.doc', 2)];
  const edges = [on(1, 'debt.gap.test'), on(2, 'debt.gap.test'), on(1, 'debt.gap.doc')];

  it('is for that tag only, and not offered for one the project had, nor once something else has the tag', () => {
    const { approved } = lay(tags, project, edges);
    expect(approved.get('debt.gap')).toMatchObject({ name: 'debt.gap', items: [], approved: [] });
    expect(approved.get('debt.gap.test')).toMatchObject({ items: [doc(1), doc(2)], approved: [doc(1), doc(2)] });
    expect([approved.get('debt'), approved.get('debt.gap.doc')]).toEqual([undefined, null]);
  });

  it('takes the tag off its things, then removes it once it is on nothing', async () => {
    const remove = vi.spyOn(Tag, 'remove').mockResolvedValue(undefined);
    let broken = true;
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(
      (at) =>
        Promise.resolve({
          removeTag: () => (broken && at.id === id(2) ? Promise.reject(new Error('read-only')) : Promise.resolve()),
        }) as never,
    );
    expect(await unapprove(tags[2], PROJECT, () => undefined)).toEqual(new Map([[doc(2), 'read-only']]));
    expect(remove).not.toHaveBeenCalled();
    broken = false;
    expect(await unapprove(tags[2], PROJECT, () => undefined)).toBeUndefined();
    expect(remove.mock.calls).toEqual([['debt.gap.test', { project: PROJECT }]]);
  });
});

it('a tag map opens in its screen, any other value in its viewer', () => {
  expect(Object.keys(VALUE_SCREENS)).toEqual(['tags.map']);
});

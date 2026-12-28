/** The tag interface of the TS SDK: each call's address and body. What the calls DO is the shared contract
 *  (`tests/api/tag_operations.test.ts`). */
import { dataManager, Tag } from '@sdk';
import type { ActionInfo } from '@sdk/models/ActionInfo';
import { Task } from '@sdk/entities/task';
import { afterEach, describe, expect, it, vi } from 'vitest';

const NODE = { name: 'a.b', count: 2 };

function spy(answer: unknown) {
  return vi.spyOn(dataManager, 'callAction').mockResolvedValue(answer as never);
}
const sent = (call: ReturnType<typeof spy>) => {
  const action = call.mock.calls[0][0];
  return [action.method, action.name, action.method === 'GET' ? action.queryParameters : action.bodyParameters];
};

afterEach(() => vi.restoreAllMocks());

describe('Tag', () => {
  it.each([
    ['tree', () => Tag.tree('p1'), ['GET', 'tree', { project: 'p1' }]],
    ['tree of my own', () => Tag.tree(null), ['GET', 'tree', {}]],
    ['usage', () => Tag.usage('a.b', 'p1'), ['GET', 'usage', { name: 'a.b', project: 'p1' }]],
    ['define', () => Tag.define('a.b', { title: 'B' }), ['POST', 'define', { name: 'a.b', title: 'B' }]],
    [
      'edit',
      () => Tag.edit('a.b', { color: null }, 'p1'),
      ['POST', 'edit', { name: 'a.b', color: null, project: 'p1' }],
    ],
    ['rename', () => Tag.rename('a.b', 'a.c', 'p1'), ['POST', 'rename', { name: 'a.b', new: 'a.c', project: 'p1' }]],
    ['remove', () => Tag.remove('a.b', { detach: true }), ['POST', 'remove', { name: 'a.b', detach: true }]],
  ])('%s', async (_name, run, expected) => {
    const call = spy({ tags: [NODE] });
    await run();
    expect(sent(call)).toEqual(expected);
  });

  it('replaces a tag on an item in one call, and the item has the list the backend stored', async () => {
    const task = new Task({ id: crypto.randomUUID(), tags: ['a.b', 'x'] });
    const call = spy({ tags: ['a.c', 'x'] });
    await task.replaceTag('a.b', 'a.c');
    expect(sent(call)).toEqual(['POST', 'tags', { replaces: 'a.b' }]);
    expect(call.mock.calls[0][0].subpath).toBe('a.c');
    expect(task.tags).toEqual(['a.c', 'x']);
  });
});

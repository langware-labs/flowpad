/** Callers of the same GET share one request, until something changed: what was asked before it may be from before it. */
import { ActionInfo, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { EventBus } from '@sdk/tags/EventBus';
import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => vi.restoreAllMocks());

const news = () => EventBus.deliver({ id: '1', timestamp: '', tag: 'any.news', target: 'test:1', data: {}, ctx: { origin: 'local_server' } });
const nothing = () => {};
const write = () => {
  const action = new ActionInfo('save', 'project', null, 'POST');
  action.bodyParameters = {};
  return dataManager.callAction(action);
};

it.each([
  ['nothing happened', nothing, 1],
  ['the backend said something changed', news, 2],
  ['this window changed something', write, 2],
])('%s', async (_, happens, requests) => {
  vi.spyOn(apiClient, 'post').mockResolvedValue({});
  const answers: ((value: string) => void)[] = [];
  const get = vi.spyOn(apiClient, 'get').mockImplementation(() => new Promise((done) => answers.push(done)));
  const read = () => dataManager.callAction<void, string>(new ActionInfo('state', 'project', null, 'GET'));

  const before = read();
  await Promise.resolve(happens());
  const after = [read(), read()];
  expect(get).toHaveBeenCalledTimes(requests);
  answers.forEach((answer, n) => answer(`answer ${n + 1}`));
  expect([await before, ...(await Promise.all(after))]).toEqual(['answer 1', `answer ${requests}`, `answer ${requests}`]);
});

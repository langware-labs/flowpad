/**
 * A help task someone else assigned to me, closed here: the hub sends the change back as a websocket
 * `create` data-op (not `update`). A live list that already held the task skipped it — the "Asked of you"
 * badge kept counting a closed task until a reload. Enters where the frame enters: the ConnectionManager.
 */
import { dataManager, QueryFilter, QueryRequest, Task, TaskKind } from '@sdk';
import apiClient from '@sdk/client';
import { ConnectionManager } from '@sdk/websocket';
import { afterEach, expect, it, vi } from 'vitest';

const ID = '3b1e8a52-6f0c-4b8e-9a3d-2c7f5e1d9a40';
const task = (status: string) => ({
  type: 'task',
  id: ID,
  title: 'onboarding message does not appear (2)',
  kind: TaskKind.STANDARD,
  remote: true,
  status,
  assignee: 'me@example.com',
  reporter: 'ami@example.com',
});

const managers: ConnectionManager[] = [];
afterEach(() => {
  for (const m of managers.splice(0)) m.dispose();
  vi.restoreAllMocks();
});

it('a websocket create for a task a live list already holds updates the row in that list', async () => {
  await dataManager.clearCache();
  const manager = new ConnectionManager();
  managers.push(manager);
  dataManager.attach_connection_manager(manager);
  vi.spyOn(apiClient, 'get').mockResolvedValue([task('to_do')] as never);

  let rows: Task[] = [];
  let renders = 0;
  const request = new QueryRequest({
    type: Task.type,
    scope: [],
    name: 'test:sharedPlainTasks',
    query: new QueryFilter({ match: { kind: TaskKind.STANDARD, remote: true } }),
    callback: (next: Task[]) => {
      rows = next;
      renders++;
    },
  });
  const unsub = await dataManager.watchQuery(request);
  const before = renders;

  manager.onDataOpMessage({
    message_type: 'data_op_msg',
    message_id: 'm-1',
    instance_id: 1,
    to_entity: `task-${ID}`,
    op: 'create',
    data: task('done'),
  } as never);

  // What a render reads: the list was told to redraw, and its row now says done.
  expect(renders).toBeGreaterThan(before);
  expect(rows[0]?.status).toBe('done');
  unsub();
});

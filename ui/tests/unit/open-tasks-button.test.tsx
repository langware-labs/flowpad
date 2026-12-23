/**
 * The Stream Inbox's task counter asks for the open tasks only. It used to load every task there is, each
 * with its whole text, to show how many of them are open.
 */
import { dataManager, QueryFilter, Task } from '@sdk';
import apiClient from '@sdk/client';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { OpenTasksButton } from '@src/components/stream-inbox-view/OpenTasksButton';
import { ALL_TASK_STATUSES, isOpenTask } from '@src/components/task-bar/task-utils';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() } }),
}));

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  await dataManager.clearCache();
});

it('counts every open task and loads no closed one', async () => {
  // Every status a task can have, and two that older rows carry.
  const stored = [...ALL_TASK_STATUSES, 'archived', 'open'].map((status, i) => ({
    type: Task.type,
    id: `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`,
    title: status,
    status,
  }));
  let loaded: typeof stored = [];
  vi.spyOn(apiClient, 'get').mockImplementation((_url, config) => {
    const match = config?.params?.filter?.match;
    loaded = match ? stored.filter((row) => new QueryFilter({ match }).validate(row)) : stored;
    return Promise.resolve(loaded);
  });

  render(<OpenTasksButton />);

  expect((await screen.findByTestId('stream-inbox-tasks-count')).textContent).toBe(
    String(stored.filter(isOpenTask).length),
  );
  expect(loaded.filter((row) => !isOpenTask(row)).map((row) => row.status)).toEqual([]);
});

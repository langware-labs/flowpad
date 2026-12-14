/**
 * My tasks — the help button's lists at full size. The two tabs never share a task; a recap is the
 * task-recap block's value, shown by the task.recap viewer.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  rows: [] as unknown[],
  incoming: [] as unknown[],
  start: vi.fn(),
  kindValue: vi.fn(),
  setStatus: vi.fn(),
  openPage: vi.fn(),
}));
vi.mock('@src/hooks/use-my-vibe-tasks', async (orig) => {
  const real = await orig<typeof import('@src/hooks/use-my-vibe-tasks')>();
  return { ...real, useMyVibeTasks: () => ({ rows: h.rows, incoming: h.incoming, local: [], staffTickets: [], unread: 0 }) };
});
vi.mock('@src/components/my-tasks/task-recap-call', async (orig) => {
  const real = await orig<typeof import('@src/components/my-tasks/task-recap-call')>();
  return { ...real, startTaskRecap: h.start };
});
vi.mock('@src/components/value-viewer/KindValue', () => ({
  KindValue: (props: { kind: string; value: unknown }) => (h.kindValue(props), null),
}));
vi.mock('@src/components/conversation/task-it', () => ({ setTaskStatus: h.setStatus }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn(), openPage: h.openPage }, currentDock: null }),
}));

import { Task } from '@sdk';
import { MyTasksView } from '@src/components/my-tasks/MyTasksView';
import type { VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';

const row = (id: string, status: string, conversationId: string | null = `c-${id}`): VibeTaskRow => ({
  task: Object.assign(new Task(), { id, title: `task ${id}`, status, assignee: 'me@x.com' }),
  conversationId,
  unread: 0,
});

afterEach(() => {
  cleanup();
  h.rows = [];
  h.incoming = [];
  h.start.mockReset();
  h.kindValue.mockReset();
  h.setStatus.mockReset();
  h.openPage.mockReset();
});

describe('MyTasksView', () => {
  it('a task is in one tab only: asked of me and unanswered needs me, answered waits on them', () => {
    h.incoming = [row('asked', 'to_do'), row('answered', 'waiting_reply')];
    const { unmount } = render(<MyTasksView pointer={null} />);
    expect(screen.getByTestId('my-tasks-view')).toHaveTextContent('Needs you (1)');
    expect(screen.getByTestId('my-tasks-view')).toHaveTextContent('Open tasks (1)');
    expect(screen.getByText('task asked')).toBeInTheDocument();
    expect(screen.queryByText('task answered')).not.toBeInTheDocument();
    unmount();
    render(<MyTasksView pointer="open" />);
    expect(screen.getByText('task answered')).toBeInTheDocument();
    expect(screen.queryByText('task asked')).not.toBeInTheDocument();
  });

  it('Recap reads the task, starts the recap block, and shows its task.recap through the viewer', async () => {
    h.incoming = [row('t1', 'to_do')];
    const recap = { task: 't1', summary: 'Ami waits on you — nudge?', actions: [] };
    h.start.mockImplementation((_id: string, read: (c: unknown) => void) => (read({ state: 'completed', result: { exit_code: 0, value: recap }, error: null }), Promise.resolve()));
    render(<MyTasksView pointer={null} />);
    fireEvent.click(screen.getByTestId('my-tasks-recap-t1'));
    await waitFor(() => expect(h.kindValue).toHaveBeenCalledWith(expect.objectContaining({ kind: 'task.recap', value: recap })));
    expect(h.start).toHaveBeenCalledWith('t1', expect.any(Function));
  });

  it('a recap that did not finish says why', async () => {
    h.incoming = [row('t1', 'to_do')];
    h.start.mockImplementation((_id: string, read: (c: unknown) => void) => (read({ state: 'completed', result: { exit_code: 1, value: null, detail: 'Recap a task: returned a value that is not a task.recap' }, error: null }), Promise.resolve()));
    render(<MyTasksView pointer={null} />);
    fireEvent.click(screen.getByTestId('my-tasks-recap-t1'));
    expect(await screen.findByText(/not a task.recap/)).toBeInTheDocument();
  });
});

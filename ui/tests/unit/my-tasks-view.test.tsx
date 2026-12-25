/**
 * My tasks — the help button's lists at full size. The two tabs never share a task; a recap is the
 * the task's kept `recap`, shown by the task.recap viewer; only a click starts an agent.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  mobile: false,
  rows: [] as unknown[],
  incoming: [] as unknown[],
  start: vi.fn(),
  call: vi.fn(),
  kindValue: vi.fn(),
  setStatus: vi.fn(),
  openPage: vi.fn(),
  openDock: vi.fn(),
  dock: null as { page: string } | null,
  sessions: [] as unknown[],
}));
vi.mock('@src/components/entity-batch/EntityBatchHydrator', () => ({ useEntityBatch: () => h.sessions }));
vi.mock('@src/hooks/use-my-vibe-tasks', async (orig) => {
  const real = await orig<typeof import('@src/hooks/use-my-vibe-tasks')>();
  return { ...real, useMyVibeTasks: () => ({ rows: h.rows, incoming: h.incoming, local: [], unread: 0 }) };
});
vi.mock('@src/components/value-viewer/KindValue', () => ({
  KindValue: (props: { kind: string; value: unknown }) => (h.kindValue(props), null),
}));
vi.mock('@src/hooks/use-mobile', async (orig) => ({
  ...await orig<typeof import('@src/hooks/use-mobile')>(),
  useMobileLayout: () => h.mobile,
}));
vi.mock('@src/components/conversation/task-it', async (orig) => ({
  ...await orig<typeof import('@src/components/conversation/task-it')>(),
  setTaskStatus: h.setStatus,
  useTaskAccess: () => ({ canEdit: true }),
  TaskOwnerMenu: () => null,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock, openPage: h.openPage }, currentDock: h.dock }),
}));

import { Task, TaskKind } from '@sdk';
import { MobileTaskDetails } from '@src/components/assets/editor/task/MobileTaskDetails';
import { MyTasksView } from '@src/components/my-tasks/MyTasksView';
import { myCompletedTasks, type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';

const row = (id: string, status: string, over: Partial<Task> = {}, messages = 2): VibeTaskRow => ({
  task: Object.assign(new Task(), { id, title: `task ${id}`, status, assignee: 'me@x.com', startRecap: () => h.start(id), readRecapCall: () => h.call(id), ...over }),
  conversationId: `c-${id}`,
  unread: 0,
  messages,
});

const saved = (id: string, messages = 2) => ({
  recap: { task: id, summary: `recap of ${id}`, actions: [{ label: 'Nudge' }] },
  at: new Date(Date.now() - 5 * 3_600_000).toISOString(),
  title: `task ${id}`,
  status: 'to_do',
  assignee: 'me@x.com',
  messages,
});
const shown = (id: string) => h.kindValue.mock.calls.map(([p]) => p.value).findLast((v) => v.task === id);

afterEach(() => {
  cleanup();
  h.mobile = false;
  h.rows = [];
  h.incoming = [];
  h.start.mockReset().mockResolvedValue({});
  h.call.mockReset();
  h.kindValue.mockReset();
  h.setStatus.mockReset();
  h.openPage.mockReset();
  h.openDock.mockReset();
  h.dock = null;
  h.sessions = [];
});

describe('MyTasksView', () => {
  it('phone Open includes both desktop lists, and Needs you opens the bare route', () => {
    h.mobile = true;
    h.incoming = [row('asked', 'to_do'), row('answered', 'waiting_reply')];
    render(<MyTasksView pointer="all" />);
    expect(screen.getByText('task asked')).toBeInTheDocument();
    expect(screen.getByText('task answered')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('my-tasks-tab-needs-me'));
    expect(h.openPage).toHaveBeenCalledWith(expect.anything(), expect.anything(), undefined);
  });

  it('Done keeps my own and shared history, excluding other people’s and archived tasks', () => {
    const done = (id: string, over: Partial<Task> = {}) => row(id, 'done', { kind: TaskKind.STANDARD, ...over }).task;
    const mine = done('own');
    const given = done('given', { remote: true, reporter: 'me@x.com', assignee: 'other@x.com' });
    const hidden = [done('archived', { archived_at: '2026-12-23' }), done('other', { assignee: 'other@x.com' })];
    expect(myCompletedTasks([mine, given, ...hidden], 'me@x.com')).toEqual([mine, given]);
  });

  it('keeps a failed undo completed and clears the completion time on a saved undo', async () => {
    const { task } = row('mine', 'to_do');
    const save = vi.spyOn(task, 'save').mockResolvedValue(task);
    vi.spyOn(task, 'markEdit').mockImplementation(() => undefined);
    const people = { me: { email: task.assignee }, name: () => 'Me', label: () => 'Me', person: () => null };
    const details = within(render(<MobileTaskDetails task={task} people={people} />).container);
    const complete = details.getByTestId('mobile-task-complete');
    fireEvent.click(complete);
    await waitFor(() => expect(complete).toHaveTextContent('Undo completion'));
    const completed = task.completed_at;
    expect(completed).toBeTruthy();
    save.mockRejectedValueOnce(new Error('offline'));
    fireEvent.click(complete);
    expect(await details.findByRole('alert')).toHaveTextContent('offline');
    expect(task).toMatchObject({ status: 'done', completed_at: completed });
    fireEvent.click(complete);
    await waitFor(() => expect(complete).toHaveTextContent('Mark done'));
    expect(task).toMatchObject({ status: 'to_do', completed_at: null });
  });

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

  it('the last recap shows on open, with its age; one the task moved past says why and offers no actions', () => {
    h.incoming = [row('same', 'to_do', { recap: saved('same') }), row('talked', 'to_do', { recap: saved('talked') }, 4)];
    render(<MyTasksView pointer={null} />);
    expect(shown('same').actions).toHaveLength(1);
    expect(screen.getByTestId('my-tasks-recap-same-state')).toHaveTextContent('Up to date');
    expect(shown('talked')).toMatchObject({ summary: 'recap of talked', actions: [] });
    expect(screen.getByTestId('my-tasks-recapped-talked')).toHaveTextContent('Recapped 5h ago·2 new messages since');
    expect(h.start).not.toHaveBeenCalled();
  });

  it('Update recaps starts only the tasks that need one; ticked rows are recapped whatever their state', async () => {
    h.start.mockResolvedValue({});
    h.incoming = [row('same', 'to_do', { recap: saved('same') }), row('talked', 'to_do', { recap: saved('talked') }, 4), row('never', 'to_do')];
    render(<MyTasksView pointer={null} />);
    const button = screen.getByTestId('my-tasks-recap-selected');
    expect(button).toHaveTextContent('Update recaps (2)');
    fireEvent.click(button);
    expect(h.start.mock.calls.flat()).toEqual(['talked', 'never']);
    h.start.mockClear();
    fireEvent.click(screen.getByLabelText('task same'));
    expect(button).toHaveTextContent('Recap selected (1)');
    fireEvent.click(button);
    expect(h.start.mock.calls.flat()).toEqual(['same']);
    await waitFor(() => expect(button).toHaveTextContent('Update recaps (2)'));
  });

  it('a row names the session working on the task and opens it; a task with none shows a dash', () => {
    h.sessions = [{ id: 'p1', name: 'Fix the refresh' }];
    h.incoming = [row('with', 'to_do', { my_process_id: 'p1' }), row('without', 'to_do')];
    render(<MyTasksView pointer={null} />);
    expect(screen.queryByTestId('my-tasks-session-without')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Fix the refresh'));
    expect(h.openDock.mock.calls[0][0].toUrl()).toContain('agentic_process-p1');
  });

  it.each([['desk', 'task-'], ['hub', 'conversation/c-']])('on the %s a row opens %s<id>', (page, target) => {
    const id = '7a5c0001-0000-4000-8000-000000000001';
    h.dock = { page };
    h.incoming = [row(id, 'to_do')];
    render(<MyTasksView pointer={null} />);
    fireEvent.click(screen.getByText(`task ${id}`));
    expect(h.openDock.mock.calls[0][0].toUrl()).toContain(target + id);
  });

  it('a run that failed says why under the recap it did not replace', async () => {
    h.call.mockResolvedValue({ call_id: 'run', state: 'completed', error: null, result: { exit_code: 1, value: null, detail: 'exit 1: no receipt' } });
    h.incoming = [row('t1', 'to_do', { recap: saved('t1'), recap_call: 'run' })];
    render(<MyTasksView pointer={null} />);
    expect(screen.getByTestId('my-tasks-recap-t1-state')).toHaveTextContent('Updating…');
    expect(await screen.findByTitle('exit 1: no receipt')).toHaveTextContent('Could not update the recap: the agent did not finish.');
    expect(shown('t1').summary).toBe('recap of t1');
    expect(screen.getByTestId('my-tasks-recap-t1')).toBeInTheDocument();
  });
});

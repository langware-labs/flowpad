/**
 * My tasks — the help button's lists at full size. The two tabs never share a task; a recap's action is
 * one click that says, hands over and moves the task; ✎ edits the same card before Update.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  rows: [] as unknown[],
  incoming: [] as unknown[],
  post: vi.fn(),
  reply: vi.fn(),
  setStatus: vi.fn(),
  openPage: vi.fn(),
}));
vi.mock('@src/hooks/use-my-vibe-tasks', async (orig) => {
  const real = await orig<typeof import('@src/hooks/use-my-vibe-tasks')>();
  return { ...real, useMyVibeTasks: () => ({ rows: h.rows, incoming: h.incoming, local: [], staffTickets: [], unread: 0 }) };
});
vi.mock('@sdk/client', () => ({ default: { post: h.post } }));
vi.mock('@sdk/entities/notifications', () => ({ sendReply: h.reply }));
vi.mock('@src/components/conversation/task-it', () => ({ setTaskStatus: h.setStatus }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn(), openPage: h.openPage }, currentDock: null }),
}));

import { Task } from '@sdk';
import { applyTaskAction, MyTasksView } from '@src/components/my-tasks/MyTasksView';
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
  h.post.mockReset();
  h.reply.mockReset();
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

  it('Recap shows the line and its actions; an edited action posts what the card says', async () => {
    h.incoming = [row('t1', 'to_do')];
    h.post.mockResolvedValue({
      t1: { summary: 'Ami waits on you — nudge?', actions: [{ label: 'Nudge Ami', message: 'Ami?', status: 'waiting_reply' }] },
    });
    render(<MyTasksView pointer={null} />);
    fireEvent.click(screen.getByTestId('my-tasks-recap-t1'));
    expect(await screen.findByText('Ami waits on you — nudge?')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('my-tasks-action-edit'));
    fireEvent.change(await screen.findByDisplayValue('Ami?'), { target: { value: 'Ami, any news?' } });
    fireEvent.click(screen.getByTestId('my-tasks-action-update'));

    await waitFor(() => expect(screen.getByTestId('my-tasks-done-t1')).toBeInTheDocument());
    expect(h.reply).toHaveBeenCalledWith({ conversationId: 'c-t1' }, 'Ami, any news?');
    expect(h.setStatus).toHaveBeenCalledWith(expect.objectContaining({ id: 't1' }), 'waiting_reply');
  });
});

describe('applyTaskAction', () => {
  it('says, hands over, then moves — and gives back what Undo restores', async () => {
    h.post.mockResolvedValue({});
    const r = row('t2', 'to_do');
    const assign = vi.spyOn(r.task, 'assign').mockResolvedValue({ conversationId: null, self: false });
    const before = await applyTaskAction(r, { label: 'Hand to Dana', message: 'Dana, yours.', assignee: 'dana@x.com', status: 'in_progress' });
    expect(h.reply).toHaveBeenCalledWith({ conversationId: 'c-t2' }, 'Dana, yours.');
    expect(h.setStatus).toHaveBeenCalledWith(r.task, 'in_progress');
    expect(assign).toHaveBeenCalledWith('dana@x.com', { notify: false });
    expect(before).toEqual({ assignee: 'me@x.com', status: 'to_do' });
  });

  it('a task with no conversation says nothing, and its new owner is told by the assignment', async () => {
    h.post.mockResolvedValue({});
    const r = row('t3', 'to_do', null);
    const assign = vi.spyOn(r.task, 'assign').mockResolvedValue({ conversationId: null, self: false });
    await applyTaskAction(r, { label: 'Hand to Dana', message: 'Dana?', assignee: 'dana@x.com' });
    expect(h.reply).not.toHaveBeenCalled();
    expect(assign).toHaveBeenCalledWith('dana@x.com', { notify: true });
  });
});

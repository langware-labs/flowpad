/** The help request's task bar: a plain task's status and owner; closing it for someone else asks for a line. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ tasks: [] as unknown[], send: vi.fn() }));
vi.mock('@sdk/entities/notifications', async (orig) => ({ ...(await orig<object>()), sendReply: h.send }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));
vi.mock('@src/hooks/use-my-email', async (orig) => ({
  ...(await orig<object>()),
  useTaskViewer: () => ({ user_id: 'bob' }),
}));
vi.mock('@src/components/task-bar/task-people', () => ({
  useTaskPeople: () => ({ me: { user_id: 'bob' }, name: () => 'Dana', label: () => 'Dana', person: () => null }),
}));
vi.mock('@src/components/conversation/task-it', async (orig) => ({
  ...(await orig<object>()),
  useConversationTasks: () => h.tasks,
  TaskMenus: ({ status }: { status: (readOnly: boolean) => React.ReactNode }) => status(false),
}));

import { Task, TaskKind } from '@sdk';
import { HelpRequestBar } from '@src/components/help/help-request';

const CONV = crypto.randomUUID();
/** Bob's view of a request Dana asked of him, in their conversation. */
const show = (over: Record<string, unknown> = {}) => {
  const task = new Task({
    id: crypto.randomUUID(),
    kind: TaskKind.VIBE,
    status: 'to_do',
    assignee_id: 'bob',
    reporter_id: 'dana',
    ...over,
  });
  vi.spyOn(task, 'conversationId', 'get').mockReturnValue(CONV);
  task.save = vi.fn().mockResolvedValue(undefined);
  task.markEdit = vi.fn();
  h.tasks = [task];
  render(<HelpRequestBar conversationId={CONV} onLaunchWorker={vi.fn()} />);
  return task;
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('HelpRequestBar', () => {
  it('In progress is the task alone: one click, no message', async () => {
    const task = show();
    expect(screen.getByTestId('task-status-to_do')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByTestId('task-status-in_progress'));
    await waitFor(() => expect(task.status).toBe('in_progress'));
    expect(h.send).not.toHaveBeenCalled();
  });

  it('Waiting for reply is picked by hand, and only when someone else asked', async () => {
    const task = show();
    fireEvent.click(screen.getByTestId('task-status-waiting_reply'));
    await waitFor(() => expect(task.status).toBe('waiting_reply'));
    expect(h.send).not.toHaveBeenCalled();
    cleanup();
    show({ reporter_id: 'bob' }); // a task I gave myself has nobody to wait for
    expect(screen.queryByTestId('task-status-waiting_reply')).toBeNull();
  });

  it("the helper's Done asks for a line; a usual one is sent once, then the task closes", async () => {
    h.send.mockResolvedValue({});
    const task = show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    expect(task.status).toBe('to_do');
    const line = screen.getAllByTestId('task-done-line')[1];
    fireEvent.click(line);
    fireEvent.click(line);
    await waitFor(() => expect(task.status).toBe('done'));
    expect(h.send).toHaveBeenCalledTimes(1);
    expect(h.send).toHaveBeenCalledWith({ conversationId: CONV }, 'Done as asked.');
  });

  it('the prompt is placed against the status row, not left off-screen', async () => {
    show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    // Radix keeps a popover without an anchor at `translate(0, -200%)`.
    const placed = screen.getByTestId('task-done-prompt').closest<HTMLElement>('[data-radix-popper-content-wrapper]');
    await waitFor(() => expect(placed?.style.transform).toMatch(/^translate\(-?\d+px, -?\d+px\)$/));
  });

  it('a line of my own closes it the same way', async () => {
    h.send.mockResolvedValue({});
    const task = show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    expect(screen.getByTestId('task-done-send')).toBeDisabled();
    fireEvent.change(screen.getByTestId('task-done-text'), { target: { value: ' moved to the new server ' } });
    fireEvent.click(screen.getByTestId('task-done-send'));
    await waitFor(() => expect(task.status).toBe('done'));
    expect(h.send).toHaveBeenCalledWith({ conversationId: CONV }, 'moved to the new server');
  });

  it('a line that could not be sent leaves the task as it was', async () => {
    h.send.mockRejectedValue(new Error('offline'));
    const task = show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    fireEvent.click(screen.getAllByTestId('task-done-line')[0]);
    await waitFor(() => expect(screen.getAllByTestId('task-done-line')[0]).toBeEnabled());
    expect(task.status).toBe('to_do');
  });

  it('the helper gets the worker on their turn only; the help-only buttons are gone', () => {
    show();
    expect(screen.getByTestId('help-launch-worker')).toBeVisible();
    for (const id of ['help-need-info', 'help-fixed']) expect(screen.queryByTestId(id)).toBeNull();
    cleanup();
    show({ status: 'waiting_reply' });
    expect(screen.getByTestId('help-request-note')).toHaveTextContent('Waiting for Dana');
    expect(screen.queryByTestId('help-launch-worker')).toBeNull();
  });

  it("the asker's Done closes their own request with no prompt and no message", async () => {
    const task = show({ assignee_id: 'someone-else', reporter_id: 'bob', status: 'waiting_reply' });
    fireEvent.click(screen.getByTestId('task-status-done'));
    await waitFor(() => expect(task.status).toBe('done'));
    expect(screen.queryByTestId('task-done-prompt')).toBeNull();
    expect(h.send).not.toHaveBeenCalled();
  });
});

/** The help request's task bar: its status in one click, and the helper's next step on their turn. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ tasks: [] as unknown[], messages: [] as unknown[], send: vi.fn(), setStatus: vi.fn() }));
vi.mock('@sdk/entities/notifications', async (orig) => ({ ...(await orig<object>()), sendReply: h.send }));
vi.mock('@sdk/react/hooks', async (orig) => ({
  ...(await orig<object>()),
  useEntitiesQuery: () => ({ data: h.messages }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));
vi.mock('@src/components/task-bar/task-people', () => ({
  useTaskPeople: () => ({ me: { user_id: 'bob' }, name: () => 'Dana', label: () => 'Dana', person: () => null }),
}));
vi.mock('@src/components/conversation/task-it', async (orig) => ({
  ...(await orig<object>()),
  useConversationTasks: () => h.tasks,
  setTaskStatus: h.setStatus,
  TaskMenus: ({ status }: { status: (readOnly: boolean) => React.ReactNode }) => status(false),
}));

import { Task, TaskKind } from '@sdk';
import { HelpRequestBar } from '@src/components/help/help-request';

const CONV = crypto.randomUUID();
const show = (over: Record<string, unknown> = {}) => {
  const task = new Task({ id: crypto.randomUUID(), kind: TaskKind.VIBE, status: 'to_do', assignee_id: 'bob', ...over });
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
    await waitFor(() => expect(h.setStatus).toHaveBeenCalledWith(task, 'in_progress'));
    expect(h.send).not.toHaveBeenCalled();
  });

  it("the helper's Done tells the asker once, then closes the task", async () => {
    h.send.mockResolvedValue({});
    const task = show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    fireEvent.click(screen.getByTestId('task-status-done'));
    await waitFor(() => expect(h.setStatus).toHaveBeenCalledWith(task, 'done'));
    expect(h.send).toHaveBeenCalledTimes(1);
  });

  it('a Done that could not be sent leaves the task as it was', async () => {
    h.send.mockRejectedValue(new Error('offline'));
    show();
    fireEvent.click(screen.getByTestId('task-status-done'));
    await waitFor(() => expect(screen.getByTestId('task-status-done')).toBeEnabled());
    expect(h.setStatus).not.toHaveBeenCalled();
  });

  it('offers the next step on my turn only, and stays while the other side has it', () => {
    show();
    for (const id of ['help-launch-worker', 'help-need-info', 'help-fixed'])
      expect(screen.getByTestId(id)).toBeVisible();
    cleanup();
    show({ status: 'waiting_reply' });
    expect(screen.getByTestId('help-request-note')).toHaveTextContent('Waiting for Dana');
    expect(screen.queryByTestId('help-fixed')).toBeNull();
  });

  it('the asker sees and sets the task, with no helper buttons; their Done sends nothing', async () => {
    const task = show({ assignee_id: 'someone-else', status: 'waiting_reply' });
    expect(screen.queryByTestId('help-fixed')).toBeNull();
    fireEvent.click(screen.getByTestId('task-status-done'));
    await waitFor(() => expect(h.setStatus).toHaveBeenCalledWith(task, 'done'));
    expect(h.send).not.toHaveBeenCalled();
  });
});

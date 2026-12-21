import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import type { Task } from '@sdk';
import { ConversationTasksButton } from '@src/components/conversation/ConversationTasksButton';

vi.mock('@src/hooks/use-my-email', () => ({
  useMyEmail: () => 'eran@x.com',
  useTaskViewer: () => ({ user_id: null, email: 'eran@x.com' }),
}));

/** The conversation header's Tasks button: every task counted, a click lists them in a dialog. */
describe('ConversationTasksButton', () => {
  const onShowMessage = vi.fn();
  const show = (tasks: Task[]) =>
    render(
      <MemoryRouter>
        <ConversationTasksButton tasks={tasks} title="Browser setup fails with 403" onShowMessage={onShowMessage} />
      </MemoryRouter>,
    );

  it('is not there when the conversation has no tasks', () => {
    show([]);
    expect(screen.queryByTestId('conversation-tasks-button')).toBeNull();
  });

  it('counts every task, closed ones too, and lists them in a dialog', () => {
    show([
      { id: '1', title: 'Fix the 403', status: 'to_do' },
      { id: '2', title: 'Send the log', status: 'done' },
    ] as unknown as Task[]);
    expect(screen.getByTestId('conversation-tasks-button').textContent).toBe('Tasks2');
    fireEvent.click(screen.getByTestId('conversation-tasks-button'));
    expect(screen.getByTestId('conversation-tasks-dialog').textContent).toContain('Tasks · 2');
    expect(screen.getAllByTestId('conversation-task-row')).toHaveLength(2);
  });

  it('shows the message a task was made from, out of the dialog', () => {
    show([{ id: '1', title: 'Fix the 403', status: 'to_do', messageId: 'm1' }] as unknown as Task[]);
    fireEvent.click(screen.getByTestId('conversation-tasks-button'));
    fireEvent.click(screen.getByTestId('conversation-task-show-message'));
    expect(onShowMessage).toHaveBeenCalledWith('m1');
    expect(screen.queryByTestId('conversation-tasks-dialog')).toBeNull();
  });
});

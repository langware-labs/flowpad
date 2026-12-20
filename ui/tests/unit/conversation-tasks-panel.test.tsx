import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import { type Task, TypeId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ConversationTasksPanel } from '@src/components/conversation/ConversationTasksPanel';

vi.mock('@src/hooks/use-my-email', () => ({
  useMyEmail: () => 'eran@x.com',
  useTaskViewer: () => ({ user_id: 'u-eran', email: 'eran@x.com' }),
}));

/** Every task of one conversation — the header's Tasks dialog. */
describe('ConversationTasksPanel', () => {
  const task = (id: string, title: string, status: string, extra: Partial<Task> = {}) =>
    ({
      id,
      title,
      status,
      created_date: `2026-10-04T10:00:0${id}Z`,
      dockPointer: DockPointer.forAssetEditorByTypeId(
        'task',
        new TypeId('task', `0000000${id}-0000-4000-8000-000000000000`),
      ),
      ...extra,
    }) as unknown as Task;
  const tasks = [
    task('1', 'Ship the renderer', 'to_do', { assignee: 'ron@x.com', reporter: 'eran@x.com' }),
    task('2', 'Copy button', 'done', { assignee: 'eran@x.com' }),
    task('3', 'Fix the 403', 'to_do', { assignee: 'eran@x.com', reporter: 'ami.levy@x.com' }),
    task('4', 'Dark-mode check', 'in_progress'),
    // Known by hub user id alone: mine without an email on it.
    task('5', 'Review the copy', 'to_do', { assignee_id: 'u-eran', reporter_id: 'u-ami' }),
  ];
  const panel = (props: Partial<Parameters<typeof ConversationTasksPanel>[0]> = {}) =>
    render(
      <MemoryRouter>
        <ConversationTasksPanel tasks={tasks} onShowMessage={vi.fn()} onOpen={vi.fn()} {...props} />
      </MemoryRouter>,
    );
  const rows = () => screen.getAllByTestId('conversation-task-row');

  it('lists every task: open ones assigned to me first, then other open ones, then closed ones dimmed', () => {
    panel();
    expect(rows().map((r) => r.querySelector('.font-medium')?.textContent)).toEqual([
      'Review the copy',
      'Fix the 403',
      'Dark-mode check',
      'Ship the renderer',
      'Copy button',
    ]);
    expect(rows()[4].className).toContain('opacity-60');
    expect(rows()[0].className).not.toContain('opacity-60');
  });

  it('says who reported it and who owns it, leaving out a person it does not have', () => {
    panel();
    expect(rows()[1].textContent).toContain('Reported by: Ami Levy · Owner: Eran');
    expect(rows()[4].textContent).toContain('Owner: Eran');
    expect(rows()[4].textContent).not.toContain('Reported by');
  });

  it('opens a row into its details — status and owner that act — and "Open task" tells its host', () => {
    const onOpen = vi.fn();
    panel({ onOpen });
    expect(screen.queryByTestId('conversation-task-details')).toBeNull();
    fireEvent.click(screen.getAllByTitle('Show details')[0]);
    const details = screen.getByTestId('conversation-task-details');
    expect(details.querySelector('button[data-testid="task-status-chip"]')).not.toBeNull();
    expect(details.querySelector('button[data-testid="task-owner-chip"]')).not.toBeNull();
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('conversation-task-open'));
    expect(onOpen).toHaveBeenCalledOnce();
  });

  it('says so when the conversation has no tasks', () => {
    panel({ tasks: [] });
    expect(screen.queryByTestId('conversation-task-row')).toBeNull();
    expect(document.body.textContent).toContain('No tasks yet');
  });
});

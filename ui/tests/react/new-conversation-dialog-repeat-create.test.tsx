/**
 * "Create task": the button stays live while the task is being saved, so every further click of
 * Create saved another task, "… (2)", "… (3)".
 *
 * Live backend: the real dialog, and the tasks counted are real rows.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { dataManager, QueryRequest, Task } from '@sdk';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';
import { apiTestSetup } from '../utils/test-utils';

describe('NewConversationDialog — Create clicked again while the task is saving', () => {
  beforeAll(async () => {
    await apiTestSetup();
  });

  afterAll(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('makes one task', async () => {
    const title = `repeat create ${Date.now()}`;
    // Watches the real create (it still runs), to know when every save a click started has finished.
    const create = vi.spyOn(Task, 'createWithFreeTitle');
    render(
      <MemoryRouter>
        <NewConversationDialog open onClose={() => undefined} />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByTestId('conversation-title-input'), { target: { value: title } });
    const person = screen.getByTestId('participant-input');
    fireEvent.change(person, { target: { value: 'peer@local.test' } });
    fireEvent.keyDown(person, { key: 'Enter' });
    fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'review the copy' } });
    fireEvent.click(screen.getByRole('checkbox'));

    const submit = screen.getByTestId('new-conversation-submit');
    fireEvent.click(submit);
    fireEvent.click(submit);
    fireEvent.click(submit);
    await Promise.allSettled(create.mock.results.map((r) => r.value as Promise<Task>));

    const tasks = await dataManager.query<Task>(new QueryRequest({ type: Task.type, name: title }), true);
    expect(tasks.map((t) => t.title).filter((t) => t?.startsWith(title))).toEqual([title]);
  });
});

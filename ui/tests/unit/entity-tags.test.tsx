/** An item's own tags: each change is the `tags` action, whose answer becomes the tags shown. */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ActionInfo, Tag, Task, dataManager } from '@sdk';
import { EntityTags } from '@src/components/tags/EntityTags';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('EntityTags', () => {
  it('adds, changes and removes through the tag action, and shows the list the backend answers with', async () => {
    const user = userEvent.setup();
    vi.spyOn(Tag, 'tree').mockResolvedValue([]);
    vi.spyOn(Tag, 'define').mockResolvedValue({} as never);
    const task = new Task({ id: '0b6f3c1e-5a52-4f0e-9d0b-6f1f6f0f3a11', title: 'T', tags: [] });
    vi.spyOn(dataManager, 'getByTypeIdFromCache').mockReturnValue(task as never);
    const calls: ActionInfo[] = [];
    const answers = [['meeting-notes'], ['meeting-notes.weekly'], []];
    vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
      calls.push(info);
      return Promise.resolve({ tags: answers[calls.length - 1] } as never);
    });
    const change = async (pencil: string, typed: string) => {
      if (pencil) await user.click(await screen.findByTestId(pencil));
      await user.type(await screen.findByTestId('quick-tag-field'), `${typed}{Enter}`);
    };

    render(
      <QueryClientProvider client={new QueryClient()}>
        <EntityTags typeId={task.typeId} />
      </QueryClientProvider>,
    );
    await change('', 'Meeting Notes');
    await change('tag-pen-meeting-notes', 'weekly');
    await user.click(await screen.findByRole('button', { name: 'Remove tag meeting-notes.weekly' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Remove tag meeting-notes.weekly' })).toBeNull());

    expect(calls.map((c) => [c.name, c.targetEntity?.id, c.method, c.subpath, c.bodyParameters])).toEqual([
      ['tags', task.id, 'POST', 'meeting-notes', {}],
      ['tags', task.id, 'POST', 'meeting-notes.weekly', { replaces: 'meeting-notes' }],
      ['tags', task.id, 'DELETE', 'meeting-notes.weekly', {}],
    ]);
  });
});

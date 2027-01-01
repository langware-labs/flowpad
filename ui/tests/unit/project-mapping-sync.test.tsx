/**
 * A conversation in view (`useProjectMappingSync`): a saved match files it by itself; a switch of the app's project goes
 * to that project and never files the conversation under it.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { IConversation } from '@sdk/entities/conversation';
import type { ITask } from '@sdk/entities/task';

const h = vi.hoisted(() => ({
  mapping: {} as Record<string, string>,
  active: null as string | null,
  openDock: vi.fn(),
  stamp: vi.fn(async () => true),
}));
vi.mock('@src/components/conversation/useProjectMapping', () => ({
  useProjectMapping: () => ({ mapping: h.mapping, loaded: true }),
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: h.active ? { id: h.active } : null }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock }, currentDock: null }),
}));
vi.mock('react-router', async (real) => ({
  ...(await real<typeof import('react-router')>()),
  useNavigation: () => ({ state: 'idle' }),
}));
vi.mock('@src/components/conversation/apply-project-choice', () => ({
  loadProjectById: async (id: string) => ({ id }),
  stampProject: h.stamp,
}));

import { useProjectMappingSync } from '@src/components/conversation/useProjectMappingSync';

const MINE = '55555555-5555-4555-a555-555555555555';
const OTHER = '66666666-6666-4666-a666-666666666666';
const conversation = (fields: Partial<IConversation> = {}) => ({ id: 'conv-1', ...fields }) as IConversation;

const show = (conv: IConversation, task?: ITask) => renderHook(() => useProjectMappingSync(task, conv));
const switchTo = (view: ReturnType<typeof show>, project: string) => {
  h.active = project;
  act(() => view.rerender());
};

beforeEach(() => {
  vi.clearAllMocks();
  h.mapping = {};
  h.active = null;
});

it('files it under the saved match, without asking', async () => {
  h.mapping = { theirs: MINE };
  const conv = conversation({ remote_project_id: 'theirs' });
  show(conv);
  await waitFor(() => expect(h.stamp).toHaveBeenCalledWith({ task: undefined, conversation: conv }, { id: MINE }));
});

it('is never filed under the project on screen', () => {
  const view = show(conversation({ remote_project_id: 'theirs' }));
  switchTo(view, MINE);
  expect(h.stamp).not.toHaveBeenCalled();
  expect(h.openDock).not.toHaveBeenCalled();
});

it.each([
  ['the conversation has one', conversation({ project_id: MINE }), undefined],
  ['only its task has one', conversation(), { id: 'task-1', project_id: MINE } as ITask],
])('a first switch to another project goes there and moves nothing: %s', (_, conv, task) => {
  h.active = MINE;
  const view = show(conv, task);
  expect(h.openDock).not.toHaveBeenCalled();
  switchTo(view, OTHER);
  expect(h.openDock).toHaveBeenCalledTimes(1);
  expect(h.stamp).not.toHaveBeenCalled();
});

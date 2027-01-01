// The task recap viewer (a shipped asset, plain JS), mounted through a real viewer context.
import { describe, expect, it, vi } from 'vitest';

import type { ViewerChoice, ViewerModule } from '../../../ts_sdk/src/viewers/contract';
import { createViewerContext } from '../../../ts_sdk/src/viewers/registry';
// @ts-expect-error -- a plain-JS asset module, typed by the viewer contract
import * as recap from '../../../flow_sdk/system_projects/flowpad_assistant/agentic-assets/webapp/task-recap-viewer/viewer.js';

const mod = recap as unknown as ViewerModule;
const act = vi.fn<(path: string, body?: unknown) => Promise<unknown>>(() => Promise.resolve({}));
const ctx = createViewerContext({
  act,
  kindForm: () => Promise.resolve(null),
  choices: (kind, shape) =>
    Promise.resolve(
      mod.viewers[kind]?.[shape]
        ? [{ typeid: 'micro_app-tr', name: 'task-recap-viewer', title: 'tr', why: 'kind', kind, endpoint: 'e', module: 'viewer.js' } as ViewerChoice]
        : [],
    ),
  importModule: () => Promise.resolve(mod),
});

const value = {
  task: 't-1', status: 'to_do', conversation: 'c-1', people: [{ id: 'me@x.com', display_name: 'Me' }, { id: 'u-ami', display_name: 'Ami' }],
  summary: 'Ami waits on the notes — send them?',
  actions: [{ label: 'Nudge Ami', message: 'Ami?', status: 'waiting_reply' }],
};
const q = <T extends HTMLElement>(el: HTMLElement, id: string) => el.querySelector<T>(`[data-testid="${id}"]`)!;

describe('task recap viewer', () => {
  it('an edited action says, hands over and moves the task, in that order, and Undo puts the status back', async () => {
    const el = document.createElement('div');
    await ctx.render(el, { kind: 'task.recap', value });
    expect(q(el, 'task-recap-summary').textContent).toBe(value.summary);
    expect(q(el, 'task-recap-card').textContent).toContain('Ami?');

    q(el, 'task-recap-edit').click();
    q<HTMLTextAreaElement>(el, 'task-recap-edit-message').value = 'Ami, any news?';
    q<HTMLSelectElement>(el, 'task-recap-edit-owner').value = 'u-ami';
    q(el, 'task-recap-update').click();
    await vi.waitFor(() => expect(q(el, 'task-recap-done')).toBeTruthy());

    expect(act.mock.calls).toEqual([
      ['/api/v1/graph/conversation/c-1/add_message', { type: 'flow_message', text: 'Ami, any news?' }],
      ['/api/v1/graph/task/t-1/assign-task', { user_id: 'u-ami' }],
      ['/api/v1/task-status', { status: 'waiting', task_id: 't-1' }],
    ]);
    q(el, 'task-recap-undo').click();
    await vi.waitFor(() => expect(act).toHaveBeenLastCalledWith('/api/v1/task-status', { status: 'open', task_id: 't-1' }));
  });

  it('a recap with no actions is its summary alone', async () => {
    const el = document.createElement('div');
    await ctx.render(el, { kind: 'task.recap', value: { ...value, actions: [] } });
    expect(q(el, 'task-recap').textContent).toBe(value.summary);
  });
});

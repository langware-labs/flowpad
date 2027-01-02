/**
 * The Related list: an entity's context and a place's own rows as one table, newest first, one row pinned.
 * Its filter leaves kinds out, is remembered per place, and says so when it hides everything.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ openDock: vi.fn(), changed: null as null | (() => void) }));

vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock: h.openDock } }) }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: null }) }));
vi.mock('@sdk/types/context-relation', () => ({
  onContextChanged: (_typeId: unknown, handler: () => void) => {
    h.changed = handler;
    return () => {};
  },
}));

import { PrefKey, Task, TypeId, dataManager, instancePreferences } from '@sdk';
import { setSupportedPagesForHubMode } from '@sdk/utils/hub-runtime';
import { RelatedItems, type RelatedItem } from '@src/components/related-items/RelatedItems';

const id = (n: number) => `${String(n).repeat(8)}-2222-4222-8222-222222222222`;
const TASK = new TypeId('task', id(1));
const row = (type: string, n: number, name: string, updated: string) => ({
  direction: 'in', typeid: `${type}-${id(n)}`, type, name, kind: 'shared', role: '', via: ['user'], time: '', updated, worker_type: '',
});
const CONVERSATION = row('conversation', 2, 'Spring launch', '2026-11-01T10:00:00Z');
const PLAN = row('spec', 3, 'The plan', '2026-11-12T10:00:00Z');
const MESSAGE = row('flow_message', 4, 'A message', '2026-11-14T10:00:00Z');
const AUTOMATION = row('trigger', 5, 'Review a PR', '2026-11-10T10:00:00Z');
const FILE: RelatedItem = {
  key: 'notes.md', group: 'files', icon: null, name: 'notes.md', type: 'File', updated: new Date('2026-11-13T10:00:00Z'), open: vi.fn(),
};

let linked: ReturnType<typeof row>[];
const getContextRelations = vi.fn(({ exclude }: { exclude: string[] }) =>
  Promise.resolve(linked.filter((each) => !exclude.includes(each.type))),
);
const list = (extra: RelatedItem[] = [FILE]) => (
  <RelatedItems
    typeId={TASK}
    place="task"
    startsHidden={['messages', 'project']}
    extra={extra}
    pinned={{ typeid: CONVERSATION.typeid, action: <button type="button">Message</button> }}
    emptyHint="Drop files here"
  />
);
const names = () => screen.queryAllByTestId('related-row').map((each) => each.querySelector('button')?.textContent);
const choose = async (...groups: string[]) => {
  await userEvent.click(screen.getByTestId('related-filter'));
  for (const group of groups) await userEvent.click(await screen.findByTestId(`related-filter-${group}`));
  await userEvent.keyboard('{Escape}');
};

beforeEach(() => {
  linked = [MESSAGE, PLAN, CONVERSATION];
  vi.spyOn(instancePreferences as never, '_scheduleFlush').mockImplementation(() => undefined);
  instancePreferences.set(PrefKey.RELATED_TASK_HIDDEN, null);
  instancePreferences.set(PrefKey.RELATED_AUTOMATION_HIDDEN, null);
  vi.spyOn(dataManager, 'getAllTypeInfos').mockReturnValue(
    ['task', 'flow_message', 'project', 'shell', 'spec', 'claude_session', 'trigger'].map((type_name) => ({ type_name })) as never,
  );
  vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue({ getContextRelations } as never);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  getContextRelations.mockClear();
  setSupportedPagesForHubMode(['desk', 'hub']);
});

describe('RelatedItems', () => {
  it('an automation is a kind of its own', async () => {
    linked = [AUTOMATION, PLAN];
    render(list([]));
    await waitFor(() => expect(names()).toEqual(['The plan', 'Review a PR']));
    expect(screen.getAllByTestId('related-row')[1].textContent).toContain('Automation');
    await choose('automations');
    await waitFor(() => expect(names()).toEqual(['The plan']));
  });

  it('is one line a row on a narrow panel that is not its own to close, with a filter of its own', async () => {
    linked = [MESSAGE, PLAN];
    render(<RelatedItems typeId={new TypeId('trigger', id(5))} place="automation" startsHidden={['messages']} compact={{}} />);
    await waitFor(() => expect(screen.getAllByTestId('related-row').map((each) => each.title)).toEqual([expect.stringContaining('The plan')]));
    expect(screen.queryByTestId('related-close')).toBeNull();
    await choose('messages');
    await waitFor(() => expect(screen.getAllByTestId('related-row')).toHaveLength(2));
    expect(instancePreferences.get(PrefKey.RELATED_TASK_HIDDEN)).toBeNull();
  });

  it('pins one row with its button, then lists links and files newest first', async () => {
    render(list());
    await waitFor(() => expect(names()).toEqual(['Spring launch', 'notes.md', 'The plan']));
    expect(screen.getAllByTestId('related-row')[0].textContent).toContain('Message');
    expect(getContextRelations).toHaveBeenCalledWith({ exclude: ['flow_message', 'project', 'shell'] });
    fireEvent.click(screen.getByText('notes.md'));
    expect(FILE.open).toHaveBeenCalled();
  });

  it('shows and hides kinds, and remembers the choice for the place', async () => {
    render(list());
    await waitFor(() => expect(names()).toHaveLength(3));
    expect(screen.getByTestId('related-filter').dataset.changed).toBe('false');
    await choose('messages', 'files');
    await waitFor(() => expect(names()).toEqual(['Spring launch', 'A message']));
    expect(screen.getByTestId('related-filter').dataset.changed).toBe('true');
    cleanup();
    render(list());
    await waitFor(() => expect(names()).toEqual(['Spring launch', 'A message']));
  });

  it('tells nothing linked from everything hidden, and Show all brings it back', async () => {
    linked = [];
    render(list([]));
    expect(await screen.findByText('Nothing related yet')).toBeTruthy();
    expect(screen.getByText('Drop files here')).toBeTruthy();
    cleanup();
    linked = [PLAN];
    render(list([]));
    await waitFor(() => expect(names()).toEqual(['The plan']));
    await choose('files');
    fireEvent.click(await screen.findByTestId('related-show-all'));
    await waitFor(() => expect(names()).toEqual(['The plan']));
  });

  it('reads again when a link is added or removed', async () => {
    render(list([]));
    await waitFor(() => expect(names()).toEqual(['Spring launch', 'The plan']));
    linked = [CONVERSATION];
    act(() => h.changed?.());
    await waitFor(() => expect(names()).toEqual(['Spring launch']));
  });

  it('where the backend has no lookup, lists what the item itself names', async () => {
    setSupportedPagesForHubMode(['hub']);
    const task = new Task({ id: TASK.id, shared_context_entities: [CONVERSATION.typeid, MESSAGE.typeid] } as never);
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(((typeId: TypeId) =>
      Promise.resolve(typeId.type === 'task' ? task : { displayName: `the ${typeId.type}` })) as never);
    render(list([]));
    await waitFor(() => expect(names()).toEqual(['the conversation']));
  });
});

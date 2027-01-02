/**
 * A session's toolbar: one chip per KIND of link (messages, tasks, sessions, callbacks), each opening
 * its list. And a message's icon says which way it went.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TypeId, dataManager, type AgenticProcess } from '@sdk';

vi.mock('@src/components/conversation/EntityChip', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ContextEntityChip: ({ typeId }: { typeId: TypeId }) => <span data-testid={`chip-${String(typeId)}`} />,
}));

const nav = vi.hoisted(() => ({ openDock: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: nav }) }));
const state = vi.hoisted(() => ({
  entity: {} as { data?: object; notFound?: boolean },
  /** Rows by TypeId string; one not listed reads `entity`. */
  rows: {} as Record<string, object>,
  automation: null as Record<string, unknown> | null,
  /** Automations by trigger id; one not listed reads `automation`. */
  automations: {} as Record<string, unknown>,
  setEnabled: vi.fn(),
  runOnce: vi.fn(),
  cancel: vi.fn(),
  remove: vi.fn(),
}));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntity: (tid: unknown) => (state.rows[String(tid)] ? { data: state.rows[String(tid)] } : state.entity),
  useEntitiesQuery: () => ({ data: [] }),
}));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: { id: 'me' } }) }));
vi.mock('@src/hooks/automations/useAutomations', () => ({
  useAutomation: (id: string) => ({ automation: state.automations[id] ?? state.automation, isLoading: false, error: null }),
  useAutomations: () => ({ data: Object.entries(state.automations).map(([id, a]) => ({ ...(a as object), id })) }),
  useSetAutomationEnabled: () => ({ mutate: state.setEnabled, isPending: false }),
  useRunOnce: () => ({ mutate: state.runOnce, isPending: false }),
  useCancelAutomation: () => ({ mutate: state.cancel, isPending: false }),
  useDeleteAutomation: () => ({ mutateAsync: state.remove }),
}));

import { DeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { ProcessSourceChips } from '@src/components/terminal/interactive-terminal/ProcessSourceChips';
import { messageDirection, messageIconTag } from '@src/components/conversation/message-direction';

const conv = new TypeId('conversation', '11111111-1111-4111-8111-111111111111');
const conv2 = new TypeId('conversation', '11111112-1111-4111-8111-111111111111');
const task = (n: number) => new TypeId('task', `5555555${n}-5555-4555-8555-555555555555`);
const session = (n: number) => new TypeId('agentic_process', `6666666${n}-6666-4666-8666-666666666666`);
const msg = (n: number) => new TypeId('flow_message', `2222222${n}-2222-4222-8222-222222222222`);

const trig = (n: number) => new TypeId('trigger', `4444444${n}-4444-4444-8444-444444444444`);

function proc(context: TypeId[], relations: Record<string, string> = {}): AgenticProcess {
  vi.spyOn(dataManager, 'subscribe').mockReturnValue(() => {});
  return {
    id: '33333333-3333-4333-8333-333333333333',
    typeId: new TypeId('agentic_process', '33333333-3333-4333-8333-333333333333'),
    sharedContextEntities: context,
    contextOfType: (type: string) => context.filter((tid) => tid.type === type),
    getContextEntryData: (tid: TypeId) => (relations[String(tid)] ? { relation: relations[String(tid)] } : undefined),
  } as unknown as AgenticProcess;
}

/** Opens a chip's list and answers its rows' test ids, in order. */
function listed(slug: string, rows: RegExp): string[] {
  fireEvent.keyDown(screen.getByTestId(`process-source-${slug}`), { key: 'Enter' });
  return screen.getAllByTestId(rows).map((el) => el.dataset.testid ?? '');
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
  state.automations = {};
});

describe('ProcessSourceChips', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.entity = {};
    state.rows = {
      [String(conv)]: { displayName: 'Blank second tab' },
      [String(conv2)]: { displayName: 'Release plan' },
      [String(msg(1))]: { conversation_id: conv.id, sender_id: 'ami', sender_name: 'Ami', text: 'It opens twice' },
      [String(msg(2))]: { conversation_id: conv.id, sender_id: 'me', text: 'Fixed' },
      [String(msg(3))]: { conversation_id: conv2.id, sender_id: 'me', text: 'Ships Monday' },
    };
  });

  it('shows nothing for a session with no links', () => {
    const { container } = render(<ProcessSourceChips process={proc([])} />);
    expect(container.textContent).toBe('');
  });

  it('folds a conversation and its messages into one chip: the conversation, then each message with its way', () => {
    render(<ProcessSourceChips process={proc([conv, msg(1), msg(2)])} />);
    expect(screen.getByTestId('process-source-messages-count').textContent).toBe('2');
    expect(screen.queryByTestId(`chip-${String(conv)}`)).toBeNull();

    const rows = listed('messages', /^process-source-(conversation|message)-/);
    expect(rows).toEqual([
      `process-source-conversation-${conv.id}`,
      ...[2, 1].map((n) => `process-source-message-${msg(n).id}`),
    ]);
    const way = (n: number) => screen.getByTestId(`process-source-message-${msg(n).id}`).querySelector('[data-marker]');
    expect(way(2)?.getAttribute('title')).toBe('Sent');
    expect(way(1)?.getAttribute('title')).toBe('Received');
    expect(screen.getByTestId(`process-source-message-${msg(2).id}`).textContent).toContain('You');
    expect(screen.getByTestId(`process-source-message-${msg(1).id}`).textContent).toContain('Ami');

    fireEvent.click(screen.getByTestId(`process-source-message-${msg(1).id}`));
    expect(nav.openDock.mock.calls[0][0].pointer).toBe(`${conv.id}/message/${msg(1).id}`);
  });

  it('groups the messages of a second conversation under its own title, in the same list', () => {
    render(<ProcessSourceChips process={proc([conv, conv2, msg(1), msg(2), msg(3)])} />);
    expect(screen.getByTestId('process-source-messages-count').textContent).toBe('3');
    expect(listed('messages', /^process-source-(conversation|message)-/)).toEqual([
      `process-source-conversation-${conv.id}`,
      `process-source-message-${msg(2).id}`,
      `process-source-message-${msg(1).id}`,
      `process-source-conversation-${conv2.id}`,
      `process-source-message-${msg(3).id}`,
    ]);
  });

  it('shows a conversation with no message as the chip with no count', () => {
    render(<ProcessSourceChips process={proc([conv])} />);
    expect(screen.getByTestId('process-source-messages')).toBeTruthy();
    expect(screen.queryByTestId('process-source-messages-count')).toBeNull();
  });

  it('opens the one task on a click, and lists several behind a count', () => {
    state.rows[String(task(1))] = { displayName: 'Fix the tab', status: 'in_progress' };
    state.rows[String(task(2))] = { displayName: 'Release it', status: 'to_do' };
    const view = render(<ProcessSourceChips process={proc([task(1)])} />);
    fireEvent.click(screen.getByTestId('process-source-task'));
    expect(nav.openDock).toHaveBeenCalledTimes(1);

    view.rerender(<ProcessSourceChips process={proc([task(1), task(2)])} />);
    expect(screen.queryByTestId('process-source-task')).toBeNull();
    expect(screen.getByTestId('process-source-tasks-count').textContent).toBe('2');
    expect(listed('tasks', /^process-source-task-/)).toHaveLength(2);
    expect(screen.getByTestId(`process-source-task-${task(1).id}`).textContent).toContain('Fix the tab');
  });

  it('lists related sessions flat, each marked with what it is to this one', () => {
    for (const n of [1, 2, 3]) state.rows[String(session(n))] = { name: `Session ${n}`, status: 'closed' };
    const self = new TypeId('agentic_process', '33333333-3333-4333-8333-333333333333');
    const relations = { [String(session(1))]: 'forked_from', [String(session(2))]: 'fork' };
    render(<ProcessSourceChips process={proc([session(1), session(2), session(3), self], relations)} />);
    expect(screen.getByTestId('process-source-sessions-count').textContent).toBe('3');
    const rows = listed('sessions', /^process-source-session-/);
    // An entry saved before relations existed is a session this one reviews.
    expect(rows.map((id) => screen.getByTestId(id).querySelector('[data-marker]')?.getAttribute('title'))).toEqual([
      'Forked from',
      'Fork',
      'Forwarded from',
    ]);
    fireEvent.click(screen.getByTestId(rows[1]));
    expect(nav.openDock).toHaveBeenCalledTimes(1);
  });

  it('folds several callbacks into one counted chip', () => {
    render(<ProcessSourceChips process={proc([trig(1), trig(2)])} />);
    expect(screen.getByTestId('process-source-triggers-count').textContent).toBe('2');
    expect(screen.queryByTestId('process-source-trigger')).toBeNull();
  });

  it('keeps an ended callback in the list, marked with how it ended', () => {
    state.rows[String(trig(1))] = { name: 'Check the build', counter: 3, max_runs: 48 };
    state.rows[String(trig(2))] = { name: 'Check the commits', counter: 2, max_runs: 4, ended_reason: 'cancelled' };
    render(<ProcessSourceChips process={proc([trig(1), trig(2)])} />);
    listed('triggers', /^process-source-trigger-/);
    const row = (n: number) => screen.getByTestId(`process-source-trigger-${trig(n).id}`);
    expect(row(1).textContent).toBe('Check the build3/48');
    expect(row(1).dataset.ended).toBeUndefined();
    expect(row(2).textContent).toBe('Check the commitsCancelled · 2/4');
    expect(row(2).dataset.ended).toBe('true');
  });

  it('lists the callbacks still on before the ended ones', () => {
    state.automations = {
      [trig(1).id]: { ended_reason: 'max_runs' },
      [trig(2).id]: { ended_reason: 'cancelled' },
      [trig(3).id]: { enabled: true },
      [trig(4).id]: { enabled: false },
    };
    render(<ProcessSourceChips process={proc([trig(1), trig(2), trig(3), trig(4)])} />);
    expect(listed('triggers', /^process-source-trigger-/)).toEqual(
      [3, 4, 1, 2].map((n) => `process-source-trigger-${trig(n).id}`),
    );
  });

  it('says what each callback is and when it runs next: once, repeating, on reply', () => {
    const at = (hour: number, days = 0) => {
      const d = new Date();
      d.setDate(d.getDate() + days);
      d.setHours(hour, 30, 0, 0);
      return d.toISOString();
    };
    const automation = (schedule: object | null, next?: string) => ({
      enabled: true,
      next_run: next,
      when: schedule ? { kind: 'schedule', text: '', schedule } : { kind: 'event', text: '' },
    });
    vi.useFakeTimers({ now: new Date(new Date().setHours(9, 0, 0, 0)), toFake: ['Date'] });
    state.rows[String(trig(1))] = { name: 'Remind Itay' };
    state.rows[String(trig(2))] = { name: 'Check the page', counter: 2, max_runs: 6 };
    state.rows[String(trig(3))] = { name: 'Reply to "Can you send it?"', awaits_reply: 'flow_message-1' };
    state.rows[String(trig(4))] = { name: 'Reply to "Sorry"', awaits_reply: 'flow_message-2', counter: 1, max_runs: 1, ended_reason: 'max_runs' };
    state.automations = {
      [trig(1).id]: automation({ preset: 'once', expr: at(11, 1) }, at(11, 1)),
      [trig(2).id]: automation({ preset: 'every', expr: '10m', interval_seconds: 600 }, at(11)),
      [trig(3).id]: automation(null),
      [trig(4).id]: automation(null),
    };
    render(<ProcessSourceChips process={proc([trig(1), trig(2), trig(3), trig(4)])} />);
    listed('triggers', /^process-source-trigger-/);
    const row = (n: number) => screen.getByTestId(`process-source-trigger-${trig(n).id}`);
    const kind = (n: number) => row(n).querySelector('[data-kind]')?.getAttribute('title');
    expect([kind(1), kind(2), kind(3), kind(4)]).toEqual(['Once', 'Repeats', 'On reply', 'On reply']);
    expect(row(1).textContent).toBe('Remind ItayOnce · tomorrow 11:30 AM');
    expect(row(2).textContent).toBe('Check the pageEvery 10 min · 2/6 · next 11:30 AM');
    expect(row(3).textContent).toBe('Reply to "Can you send it?"On reply · waiting');
    expect(row(4).textContent).toBe('Reply to "Sorry"On reply · Done · 1/1');
  });

  it('pauses, resumes, cancels and deletes from the row, and the row never opens', async () => {
    const every = { kind: 'schedule', text: '', schedule: { preset: 'every', expr: '30m', interval_seconds: 1800 } };
    const automation = (n: number, more: object) => ({ id: trig(n).id, name: `Check ${n}`, enabled: true, when: every, ...more });
    state.rows[String(trig(1))] = { name: 'Check 1', counter: 31 };
    state.rows[String(trig(2))] = { name: 'Check 2' };
    state.rows[String(trig(3))] = { name: 'Check 3', counter: 2, ended_reason: 'cancelled' };
    state.automations = {
      [trig(1).id]: automation(1, {}),
      [trig(2).id]: automation(2, { when: { kind: 'schedule', text: '', schedule: { preset: 'once', expr: '' } } }),
      [trig(3).id]: automation(3, {}),
    };
    const chips = () => <ProcessSourceChips process={proc([trig(1), trig(2), trig(3)])} />;
    const view = render(chips());
    render(<DeleteAssetModal />);
    listed('triggers', /^process-source-trigger-/);
    const pauses = screen.getAllByTestId(/^callback-pause-/);
    expect(pauses.map((el) => el.title)).toEqual(['Pause']);
    fireEvent.click(pauses[0]);
    expect(state.setEnabled.mock.calls[0][0]).toEqual({ triggerId: trig(1).id, enabled: false });

    state.automations[trig(1).id] = automation(1, { enabled: false });
    view.rerender(chips());
    expect(screen.getByTestId(`process-source-trigger-${trig(1).id}`).textContent).toBe('Check 1Every 30 min · 31 · Paused');
    fireEvent.click(screen.getByTitle('Resume'));
    expect(state.setEnabled.mock.calls[1][0]).toEqual({ triggerId: trig(1).id, enabled: true });

    // A live one: the first click arms the bin (leaving it disarms), the second cancels in the open list.
    const bin = (n: number) => screen.getByTestId(`callback-delete-${trig(n).id}`);
    expect([bin(1).title, bin(2).title, bin(3).title]).toEqual(['Cancel', 'Cancel', 'Delete']);
    fireEvent.click(bin(2));
    expect(bin(2).title).toBe('Confirm: Cancel');
    fireEvent.blur(bin(2));
    fireEvent.click(bin(2));
    expect(state.cancel).not.toHaveBeenCalled();
    fireEvent.click(bin(2));
    expect(state.cancel.mock.calls[0][0]).toBe(trig(2).id);
    expect(screen.queryByTestId('delete-asset-modal')).toBeNull();

    // An ended one is deleted for real, once the dialog confirms.
    fireEvent.click(bin(3));
    expect(state.remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('delete-asset-modal-confirm'));
    expect(state.remove).toHaveBeenCalledWith(trig(3).id);
    await waitFor(() => expect(screen.queryByTestId('delete-asset-modal')).toBeNull());
    expect(nav.openDock).not.toHaveBeenCalled();
  });
});

describe('the quick card of a session with one automation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.rows = {};
    state.entity = { data: { name: 'Check the build', counter: 15, max_runs: 48 } };
    state.automation = {
      id: trig(1).id,
      name: 'Check the build',
      enabled: true,
      when: { kind: 'schedule', text: '', schedule: { preset: 'every', expr: '10m', interval_seconds: 600 } },
      then: [{ kind: 'run_process', text: '', prompt: 'Is the build ready? Post the link.' }],
      fires: 15,
      max_runs: 48,
      last_run: { ts: new Date().toISOString(), status: 'succeeded' },
      next_run: new Date(Date.now() + 600_000).toISOString(),
      until: new Date(Date.now() + 6_000_000).toISOString(),
    };
  });
  const open = () => {
    const view = render(<ProcessSourceChips process={proc([trig(1)])} />);
    fireEvent.click(screen.getByTestId('process-source-trigger'));
    return view;
  };

  it('opens over the session from the one button, and only "Open automation" leaves it', () => {
    open();
    expect(screen.getByTestId('process-source-trigger-runs').textContent).toBe('15/48');
    const card = screen.getByTestId('automation-card').textContent;
    for (const said of ['Every 10 minutes', 'Is the build ready?', '15 of 48', 'Succeeded', 'Next run', 'Ends'])
      expect(card).toContain(said);
    expect(nav.openDock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('automation-card-open'));
    expect(nav.openDock.mock.calls[0][0].options).toMatchObject({ trigger: trig(1).id });
    expect(screen.queryByTestId('automation-card')).toBeNull();
  });

  it('turns it off and stays open: Off, and no next run', () => {
    const view = open();
    fireEvent.click(screen.getByTestId('automation-card-toggle'));
    expect(state.setEnabled.mock.calls[0][0]).toEqual({ triggerId: trig(1).id, enabled: false });
    state.automation = { ...state.automation, enabled: false };
    view.rerender(<ProcessSourceChips process={proc([trig(1)])} />);
    expect(screen.getByTestId('automation-card-when').textContent).toBe('Every 10 minutes · Off');
    expect(screen.getByTestId('automation-card').textContent).not.toContain('Next run');
  });

  it('says an ended one ended: on the chip, and in the card in place of its switch and next run', () => {
    state.entity = { data: { name: 'Check the build', counter: 2, max_runs: 4, ended_reason: 'cancelled' } };
    state.automation = { ...state.automation, ended_reason: 'cancelled', ended_at: new Date().toISOString() };
    open();
    expect(screen.getByTestId('process-source-trigger').dataset.ended).toBe('true');
    expect(screen.getByTestId('process-source-trigger-runs').textContent).toBe('Cancelled · 2/4');
    expect(screen.getByTestId('automation-card-ended').textContent).toBe('Cancelled');
    expect(screen.queryByTestId('automation-card-toggle')).toBeNull();
    expect(screen.getByTestId('automation-card').textContent).not.toContain('Next run');
  });

  it('runs it now', () => {
    open();
    fireEvent.click(screen.getByTestId('automation-card-run'));
    expect(state.runOnce.mock.calls[0][0]).toMatchObject({ triggerId: trig(1).id });
  });

  it('deletes it once confirmed', async () => {
    open();
    render(<DeleteAssetModal />);
    fireEvent.click(screen.getByTestId('automation-card-delete'));
    expect(screen.queryByTestId('automation-card')).toBeNull();
    expect(state.remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('delete-asset-modal-confirm'));
    expect(state.remove).toHaveBeenCalledWith(trig(1).id);
    await waitFor(() => expect(screen.queryByTestId('delete-asset-modal')).toBeNull());
  });

  it('offers no delete on a built-in one', () => {
    state.automation = { ...state.automation, read_only: true };
    open();
    expect(screen.queryByTestId('automation-card-delete')).toBeNull();
  });

  it('keeps the unavailable chip for an automation that is not on this machine', () => {
    state.entity = { notFound: true };
    render(<ProcessSourceChips process={proc([trig(1)])} />);
    expect(screen.getByTestId(`chip-${String(trig(1))}`)).toBeTruthy();
  });
});

describe('message direction', () => {
  it('is sent when this user wrote it, received otherwise, unknown without both ids', () => {
    expect(messageDirection({ sender_id: 'me' }, 'me')).toBe('sent');
    expect(messageDirection({ sender_id: 'ami' }, 'me')).toBe('received');
    expect(messageDirection({ sender_id: 'me' }, null)).toBeNull();
    vi.spyOn(dataManager, 'iconForType').mockReturnValue('flowpad.message');
    expect(messageIconTag('sent')).toBe('flowpad.message.sent');
    expect(messageIconTag('received')).toBe('flowpad.message.received');
    expect(messageIconTag(null)).toBe('flowpad.message');
  });
});

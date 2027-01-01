/**
 * The one "needs you" list (`docs/needs-you.md`): its count is its items, pressing one opens the thing, and the one
 * pointed at has its answers. Then what a session is on it: the actions its status allows and its recap's suggestions.
 */
import '@testing-library/jest-dom/vitest';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ sessions: [] as unknown[], reminders: [] as { about: string }[] }));
vi.mock('@src/components/needs-you/use-needs-you', () => ({
  useReminderOf: (about: string) => h.reminders.find((reminder) => reminder.about === about),
}));
vi.mock('@src/store/session-queries', async (orig) => ({
  ...(await orig<typeof import('@src/store/session-queries')>()),
  useNeedsYouSessions: () => h.sessions,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useNavigationActions: () => ({}),
  useDockNavigation: () => ({}),
}));
// The window's errors: what a line's press could not do is told to them, and they give it back.
vi.mock('@src/components/errors/ErrorsProvider', async () => {
  const { create } = await import('zustand');
  const useStore = create<{ errors: AppError[] }>(() => ({ errors: [] }));
  const tell = (error: AppError) => useStore.setState({ errors: [error] });
  return { useErrors: () => ({ errors: useStore((s) => s.errors), tell, busy: new Map(), said: {} }) };
});
vi.mock('@src/components/project/ProjectIconChip', () => ({
  ProjectIconChip: ({ projectId }: { projectId?: string }) =>
    projectId ? <span data-testid="chip">{projectId}</span> : null,
}));

import { AgenticProcess, SessionStatus } from '@sdk';
import { useChatItems } from '@src/components/needs-you/chat-items';
import type { AppError } from '@src/components/errors/app-error';
import { triedError } from '@src/components/errors/errors-of';
import type { NeedsYouItem } from '@src/components/needs-you/item';
import { NeedsYouCardActions } from '@src/components/needs-you/NeedsYouDismiss';
import { NeedsYouList } from '@src/components/needs-you/NeedsYouList';
import type { Reminder } from '@src/components/needs-you/use-reminders';
import { useWaitingItems } from '@src/components/needs-you/waiting-items';
import { PendingEventsMenu } from '@src/components/calendar-view/PendingEventsMenu';

const item = (name: string, over: Partial<NeedsYouItem> = {}): NeedsYouItem => ({
  key: name,
  mark: null,
  name,
  line: `about ${name}`,
  when: '2h ago',
  open: vi.fn(),
  answers: [],
  dismiss: () => Promise.resolve(),
  ...over,
});
const list = (items: NeedsYouItem[], onLeave = vi.fn(), waiting?: NeedsYouItem[]) => (
  <NeedsYouList kind="messages" icon={null} items={items} waiting={waiting} onLeave={onLeave} onExpand={vi.fn()} />
);
const rows = () => screen.getAllByTestId('needs-you-item');
/** Shows an item's answers, as the keyboard does: with no wait. */
const point = (index = 0) => act(() => within(rows()[index]).getByTestId('needs-you-open').focus());
/** The items whose answers show. */
const pointed = () =>
  rows()
    .filter((row) => within(row).queryByTestId('needs-you-toolbar'))
    .map((row) => row.dataset.key);

describe('the list', () => {
  it('counts its rows; the one pointed at has its answers, and the one in its place once that is gone', async () => {
    const items = ['a', 'b', 'c'].map((name) => item(name, { projectId: `p-${name}` }));
    const view = render(list(items));
    expect(screen.getByTestId('needs-you-menu')).toHaveTextContent('Messages need you');
    expect(screen.getByTestId('needs-you-count')).toHaveTextContent('3');
    expect(rows()).toHaveLength(3);
    expect(pointed()).toEqual([]);

    await userEvent.hover(rows()[1]);
    expect(pointed()).toEqual([]);
    await screen.findByTestId('needs-you-toolbar');
    expect(pointed()).toEqual(['b']);
    expect(within(rows()[1]).getByTestId('chip')).toHaveTextContent('p-b');

    view.rerender(list([items[0], items[2]]));
    expect(pointed()).toEqual(['c']);
    expect(screen.getByTestId('needs-you-count')).toHaveTextContent('2');

    await userEvent.unhover(rows()[1]);
    expect(pointed()).toEqual([]);
  });

  it("answers in place: a reply in one's own words, a time to come back at, and what went wrong", async () => {
    const reply = vi.fn((_text: string) => Promise.reject(new Error('Slack is not connected')));
    const later = vi.fn((_at: Date) => Promise.resolve());
    render(
      list([
        item('replied to', { reply, later, answers: [{ label: 'Accept', run: () => Promise.resolve() }] }),
        item('b'),
      ]),
    );

    point();
    await userEvent.click(screen.getByTestId('needs-you-reply'));
    expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull();
    await userEvent.type(screen.getByTestId('needs-you-reply-input'), 'On it');
    await userEvent.hover(rows()[1]);
    expect(screen.getByTestId('needs-you-reply-input')).toHaveValue('On it');
    await userEvent.type(screen.getByTestId('needs-you-reply-input'), '{Enter}');
    expect(reply).toHaveBeenCalledWith('On it');
    // What went wrong takes the place of the answers: its chip, and under the line its card.
    await userEvent.click(await screen.findByTestId('error-chip'));
    expect(screen.getByTestId('error-card')).toHaveTextContent('Slack is not connected');

    await userEvent.click(screen.getByTestId('needs-you-later'));
    await userEvent.click(screen.getByTestId('later-choice-3h'));
    expect(later.mock.calls[0][0].getTime() - Date.now()).toBeGreaterThan(2.9 * 3_600_000);
  });

  it('one whose answer did not go through says so before it is pointed at, and is answered no other way', () => {
    const error = triedError('a', { name: 'a', what: 'Yes', text: 'HTTP 401', work: vi.fn() });
    const problem = { error, words: 'Yes not sent' };
    render(list([item('a', { problem, later: vi.fn(), answers: [{ label: 'Yes', run: vi.fn() }] }), item('b')]));
    expect(within(rows()[0]).getByTestId('needs-you-toolbar')).toHaveTextContent('Yes not sent');
    point();
    const buttons = within(within(rows()[0]).getByTestId('needs-you-toolbar')).getAllByRole('button');
    expect(buttons.map((button) => button.dataset.testid)).toEqual([
      'error-chip',
      'needs-you-later',
      'needs-you-dismiss',
    ]);
  });

  it('shows three answers, and the rest under More', async () => {
    const run = vi.fn(() => Promise.resolve());
    render(list([item('a', { answers: ['1', '2', '3', '4', '5'].map((label) => ({ label, run })) })]));
    point();
    expect(answers()).toEqual(['1', '2', '3']);
    await userEvent.click(screen.getByTestId('needs-you-more'));
    expect(answers()).toEqual(['4', '5']);
    await userEvent.click(screen.getByRole('button', { name: '5' }));
    expect(run).toHaveBeenCalledOnce();
  });

  it('has its answers at once for the keyboard', async () => {
    render(list([item('a'), item('b')]));
    await userEvent.tab();
    await userEvent.tab();
    await userEvent.tab();
    expect(document.activeElement).toBe(screen.getByTestId('needs-you-dismiss'));
    await userEvent.tab();
    expect(pointed()).toEqual(['b']);
  });

  it('shows ten and counts them all; the last row says how many more, and brings ten of them', async () => {
    render(list(Array.from({ length: 23 }, (_, index) => item(`item ${index}`))));
    expect(screen.getByTestId('needs-you-count')).toHaveTextContent('23');
    expect(rows()).toHaveLength(10);
    const more = screen.getByTestId('needs-you-show-more');
    expect(more).toHaveTextContent('13 more');
    await userEvent.click(more);
    expect(rows()).toHaveLength(20);
    await userEvent.click(more);
    expect(rows()).toHaveLength(23);
    expect(more).not.toBeInTheDocument();
  });

  it('keeps the item being replied to, when new ones push it past the ten', async () => {
    const items = Array.from({ length: 12 }, (_, index) => item(`item ${index}`, { reply: vi.fn() }));
    const view = render(list(items));
    point(9);
    await userEvent.click(screen.getByTestId('needs-you-reply'));
    await userEvent.type(screen.getByTestId('needs-you-reply-input'), 'On it');
    view.rerender(list([item('new'), ...items]));
    expect(screen.getByTestId('needs-you-reply-input')).toHaveValue('On it');
    expect(screen.getByTestId('needs-you-show-more')).toHaveTextContent('2 more');
  });

  it('opens the thing in one press, closing first', async () => {
    const onLeave = vi.fn();
    const [one, two] = [item('a'), item('b')];
    render(list([one, two], onLeave));
    await userEvent.click(screen.getAllByTestId('needs-you-open')[1]);
    expect(two.open).toHaveBeenCalledOnce();
    expect(one.open).not.toHaveBeenCalled();
    expect(onLeave).toHaveBeenCalledBefore(two.open as ReturnType<typeof vi.fn>);
  });
});

describe("Calendar's pending events", () => {
  it('are answered in place, and opened with one press that closes the menu', async () => {
    const yes = vi.fn(() => Promise.resolve());
    const [one, two] = [item('a', { answers: [{ label: 'Yes', run: yes }] }), item('b')];
    render(<PendingEventsMenu items={[one, two]} selectedId="b" />);
    await userEvent.click(screen.getByTestId('calendar-pending'));
    expect(pointed()).toEqual([]);

    point();
    await userEvent.click(screen.getByRole('button', { name: 'Yes' }));
    expect(yes).toHaveBeenCalledOnce();
    expect(one.open).not.toHaveBeenCalled();

    await userEvent.click(within(rows()[1]).getByTestId('needs-you-open'));
    expect(two.open).toHaveBeenCalledOnce();
    expect(screen.queryByTestId('calendar-pending-list')).toBeNull();
  });
});

const RECAP = {
  summary: 'Tests pass; nothing is committed yet.',
  suggestions: [{ label: 'Commit the fix', description: 'Commit the change on the current branch.' }],
};
const session = (over: Record<string, unknown>) =>
  new AgenticProcess({ id: crypto.randomUUID(), name: 'Fix upload test', status: SessionStatus.READY_DONE, ...over });

function Chats() {
  return (
    <NeedsYouList kind="chats" icon={null} items={useChatItems(new Date(0))} onLeave={vi.fn()} onExpand={vi.fn()} />
  );
}
const answers = () => screen.queryAllByTestId('needs-you-answer').map((button) => button.textContent);

describe('a session on it', () => {
  beforeEach(() => {
    h.sessions = [];
  });

  it('is its recap; a suggestion is sent as a prompt and takes it off the list first', async () => {
    const done = session({ recap: RECAP });
    const calls: string[] = [];
    done.dismiss = vi.fn(() => Promise.resolve(void calls.push('dismiss')));
    done.promptOrEnqueue = vi.fn((text: string) => Promise.resolve(void calls.push(text))) as never;
    h.sessions = [done];
    render(<Chats />);
    expect(screen.getByTestId('needs-you-line')).toHaveTextContent(RECAP.summary);
    point();
    await userEvent.click(screen.getByRole('button', { name: 'Commit the fix' }));
    expect(calls).toEqual(['dismiss', 'Commit the change on the current branch.']);
  });

  it.each([
    ['an interrupted one', { status: SessionStatus.READY_INTERRUPTED }, ['Continue']],
    [
      'a turn its recap calls stuck',
      { status: 'error.turn.timeout', recap: { ...RECAP, suggestions: [], verdict: 'stuck' } },
      ['Retry', 'Restart session'],
    ],
    ['a crashed one', { status: SessionStatus.ERROR_CRASHED }, ['Restart']],
    ['a plan', { status: SessionStatus.WAITING_PLAN, pty_mode: false }, ['Approve']],
    [
      'a question',
      {
        status: SessionStatus.WAITING_QUESTION,
        pty_mode: false,
        pending_user_input: {
          tool_name: 'AskUserQuestion',
          input: { questions: [{ question: 'Which hub?', options: [{ label: 'Staging' }, { label: 'Local' }] }] },
        },
      },
      ['Staging', 'Local'],
    ],
  ])('offers what its status allows: %s', (_what, over, offered) => {
    h.sessions = [session(over)];
    render(<Chats />);
    point();
    expect(answers()).toEqual(offered);
  });

  it('a permission prompt shows the command and is answered only in its terminal', () => {
    h.sessions = [
      session({
        status: SessionStatus.WAITING_PERMISSION,
        pending_user_input: { kind: 'permission', tool_name: 'Bash', input: { command: 'rm -rf build' } },
      }),
    ];
    render(<Chats />);
    expect(screen.getByTestId('needs-you-line')).toHaveTextContent('rm -rf build');
    point();
    expect(answers()).toEqual([]);
    expect(screen.queryByTestId('needs-you-reply')).toBeNull();
  });

  it('a refused turn is written another way, never sent again as it is', async () => {
    h.sessions = [session({ status: 'error.turn.refused' })];
    render(<Chats />);
    point();
    await userEvent.click(screen.getByRole('button', { name: 'Rephrase' }));
    expect(screen.getByTestId('needs-you-reply-input')).toHaveFocus();
  });

  it('comes first when its reminder just fired', () => {
    h.sessions = [
      session({ name: 'Asks', status: SessionStatus.WAITING_QUESTION }),
      session({ name: 'Reminded', remind_due: true, updated_date: new Date().toISOString() }),
    ];
    render(<Chats />);
    expect(rows()[0]).toHaveTextContent('Reminded');
  });
});

describe('a waiting reminder', () => {
  const reminder = (over: Partial<Reminder> = {}): Reminder => ({
    id: 'r1',
    about: '',
    name: 'Dana',
    at: new Date(Date.now() + 86_400_000),
    prompt: '',
    change: vi.fn(() => Promise.resolve()),
    remove: vi.fn(() => Promise.resolve()),
    ...over,
  });

  it('is under its list when asked for, not counted: the clock changes its time, Dismiss removes it', async () => {
    const waits = reminder({ about: `conversation-${crypto.randomUUID()}` });
    const Waiting = () => list([item('a')], vi.fn(), useWaitingItems([waits], new Date()).messages);
    render(<Waiting />);
    expect(screen.getByTestId('needs-you-count')).toHaveTextContent('1');
    expect(rows()).toHaveLength(1);
    await userEvent.click(screen.getByText('1 waiting'));
    expect(rows()[1]).toHaveTextContent('Dana');
    expect(rows()[1]).toHaveTextContent('Tomorrow');
    point(1);
    await userEvent.click(screen.getByTestId('needs-you-later'));
    await userEvent.click(screen.getByTestId('later-choice-1h'));
    expect(waits.change).toHaveBeenCalledWith(expect.any(Date));
    await userEvent.click(screen.getByTestId('needs-you-dismiss'));
    expect(waits.remove).toHaveBeenCalledOnce();
  });

  it("shows its time in the tab's card though the session is off the list, which opens it filled in to save or remove", async () => {
    const back = session({ recap: RECAP, needs_you: false });
    const waits = reminder({ about: String(back.typeId), prompt: 'Is CI green?' });
    h.reminders = [waits];
    render(<NeedsYouCardActions process={back} />);
    expect(screen.queryByTestId('needs-you-dismiss')).toBeNull();
    await userEvent.click(screen.getByTestId('needs-you-remind-set'));
    expect(screen.getByDisplayValue('Is CI green?')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('remind-save'));
    expect(waits.change).toHaveBeenCalledWith(waits.at, 'Is CI green?');
    await userEvent.click(screen.getByTestId('needs-you-remind-set'));
    await userEvent.click(screen.getByTestId('remind-remove'));
    expect(waits.remove).toHaveBeenCalledOnce();
  });
});

/**
 * "Needs you" is one number: the hand icon's badge and the My tasks page's "Needs you (n)" tab count the same
 * requests, over the same data. Regression: prod showed 35 on the icon and 3 on the page — the icon also
 * counted help-desk tickets, the page did not.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const ME = { id: 'u-me', email: 'me@x.com' };
const h = vi.hoisted(() => ({ byQuery: {} as Record<string, unknown[]>, requests: [] as unknown[], mobile: false }));

// The data is the seam: the queries answer, every selection above them is real.
vi.mock('@sdk/react/hooks', async (orig) => {
  const real = await orig<typeof import('@sdk/react/hooks')>();
  return {
    ...real,
    useEntitiesQuery: (q: { name: string }) => ({ data: h.byQuery[q.name] ?? [] }),
    useAuth: () => ({ cloudUser: { id: 'u-me' } }),
  };
});
vi.mock('@sdk/react/primary-content', async (orig) => ({
  ...(await orig<typeof import('@sdk/react/primary-content')>()),
  useAfterPrimaryContent: () => true,
}));
vi.mock('@src/hooks/use-my-email', () => ({
  useTaskViewer: () => ({ user_id: 'u-me', email: 'me@x.com' }),
  useMyEmail: () => 'me@x.com',
}));
vi.mock('@src/components/entity-batch/EntityBatchHydrator', () => ({
  useEntityBatch: () => [],
  useEntityBatchState: () => ({ data: [], settled: true }),
}));
vi.mock('@src/hooks/use-mobile', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/use-mobile')>()),
  useIsMobile: () => h.mobile,
}));
vi.mock('@src/components/contact-picker/use-contacts', async (orig) => ({
  ...(await orig<typeof import('@src/components/contact-picker/use-contacts')>()),
  useContacts: () => ({ contacts: [], refetch: () => {} }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn(), openPage: vi.fn() }, currentDock: null }),
  useNavigationActions: () => ({}),
}));

import { Conversation, dataManager, Task, TaskKind } from '@sdk';
import { AskForHelpButton } from '@src/components/help/AskForHelpButton';
import { NeedsYouProvider } from '@src/components/needs-you/use-needs-you';
import { MyTasksView } from '@src/components/my-tasks/MyTasksView';

let n = 0;
const uuid = () => `00000000-0000-4000-8000-${String(++n).padStart(12, '0')}`;
const task = (title: string, over: Partial<Task>) =>
  Object.assign(new Task(), { id: uuid(), title, status: 'to_do', kind: TaskKind.VIBE, ...over });
const ticket = (title: string, over: Partial<Conversation>) =>
  Object.assign(
    new Conversation({ id: uuid(), title, channel: 'helpdesk', status: 'open', initiated_by: 'u-guest' } as never),
    over,
  );

beforeEach(() => void vi.spyOn(dataManager, 'callAction').mockImplementation(() => Promise.resolve({ requests: h.requests })));
afterEach(() => {
  cleanup();
  h.byQuery = {};
  h.requests = [];
  h.mobile = false;
});

it('the icon badge and the page tab count the same requests; a desk ticket counts as the task it is', () => {
  const DESK = '00000000-0000-4000-8000-0000000000de';
  const desk = (title: string, over: Partial<Task>) =>
    task(title, { kind: TaskKind.STANDARD, desk_id: DESK, remote: true, ...over } as never);
  h.byQuery = {
    vibeHelpTasks: [
      task('asked-of-me', { reporter_id: 'u-dana', assignee_id: ME.id, remote: true } as never),
      task('i-asked-came-back', {
        reporter_id: ME.id,
        assignee_id: 'u-dana',
        status: 'waiting_reply',
        remote: true,
      } as never),
    ],
    openPlainTasks: [
      desk('unpicked', { reporter_id: 'u-guest' }),
      desk('picked-by-me', { reporter_id: 'u-guest', assignee_id: ME.id }),
      desk('picked-by-a-colleague', { reporter_id: 'u-guest', assignee_id: 'u-colleague' }),
      // The requester's copy: the hub never tells them who on the desk holds it.
      desk('my-desk-ask-answered', { reporter_id: ME.id, status: 'waiting_reply' }),
      // On the hub nothing is `remote`: a ticket waits on its desk there too, it is not a task of my own.
      desk('my-desk-ask-on-the-hub', { reporter_id: ME.id, remote: undefined } as never),
    ],
    // How the desk's tickets reached this machine before they were tasks: conversations. Not requests.
    openDeskTickets: [
      ticket('t-unpicked', {}),
      ticket('t-picked-by-me', { picked_up_by: [ME.id], members: [{ user_id: ME.id }] } as never),
    ],
  };
  render(
    <NeedsYouProvider>
      <AskForHelpButton projectId={null} sessionTypeId={null} origin="vibe" />
    </NeedsYouProvider>,
  );
  const badge = Number(screen.getByTestId('vibe-assign-task').getAttribute('data-needs-me'));
  render(<MyTasksView pointer={null} />);
  const tab = Number(/Needs you \((\d+)\)/.exec(screen.getByTestId('my-tasks-view').textContent ?? '')?.[1]);

  expect({ badge, tab }).toEqual({ badge: 4, tab: 4 });
});

it('"Open tasks" is one number: a desk ticket with no task here counts, and is listed, on a computer and a phone', async () => {
  // Regression: prod showed 5 in the popover and 1 on the page, which had no place for such a ticket.
  const conversation = uuid();
  const request = (title: string, conversation_id: string) =>
    ({ conversation_id, task_id: null, kind: 'desk', recipient_label: 'Help desk', title, status: 'open', delivered: false, unread: 0 });
  h.byQuery = {
    openPlainTasks: [
      task('answered', { kind: TaskKind.STANDARD, remote: true, reporter_id: 'u-dana', assignee_id: ME.id, status: 'waiting_reply' } as never),
      new Task({ id: uuid(), title: 'has a task', status: 'to_do', kind: TaskKind.STANDARD, remote: true, reporter_id: ME.id,
        shared_context_entities: [`conversation-${conversation}`] } as never),
    ],
  };
  h.requests = [request('has a task', conversation), ...Array.from({ length: 9 }, (_, i) => request(`not sent ${i}`, uuid()))];
  const read = (testId: string) => {
    const seen = { tab: screen.getByTestId(testId).textContent, listed: screen.getAllByText(/^(not sent \d|answered|has a task)$/).length };
    cleanup();
    return seen;
  };

  render(<MyTasksView pointer="open" />);
  await screen.findByText('Open tasks (11)');
  expect(read('my-tasks-tab')).toEqual({ tab: 'Needs you (0)Open tasks (11)', listed: 11 });
  h.mobile = true;
  render(<MyTasksView pointer="open" />);
  expect(read('my-tasks-tab')).toEqual({ tab: 'Open · 11Needs you · 0Done', listed: 11 });
});

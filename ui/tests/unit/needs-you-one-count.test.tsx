/**
 * "Needs you" is one number: the hand icon's badge and the My tasks page's "Needs you (n)" tab count the same
 * requests, over the same data. Regression: prod showed 35 on the icon and 3 on the page — the icon also
 * counted help-desk tickets, the page did not.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const ME = { id: 'u-me', email: 'me@x.com' };
const h = vi.hoisted(() => ({ byQuery: {} as Record<string, unknown[]> }));

// The data is the seam: the queries answer, every selection above them is real.
vi.mock('@sdk/react/hooks', async (orig) => {
  const real = await orig<typeof import('@sdk/react/hooks')>();
  return {
    ...real,
    useEntitiesQuery: (q: { name: string }) => ({ data: h.byQuery[q.name] ?? [] }),
    useAuth: () => ({ cloudUser: { id: 'u-me' } }),
  };
});
vi.mock('@sdk/react/primary-content', () => ({ useAfterPrimaryContent: () => true }));
vi.mock('@src/hooks/use-my-email', () => ({
  useTaskViewer: () => ({ user_id: 'u-me', email: 'me@x.com' }),
  useMyEmail: () => 'me@x.com',
}));
vi.mock('@src/components/entity-batch/EntityBatchHydrator', () => ({ useEntityBatch: () => [] }));
vi.mock('@src/components/help/MyHelpRequests', async (orig) => ({
  ...(await orig<typeof import('@src/components/help/MyHelpRequests')>()),
  useHelpRequests: () => [],
}));
vi.mock('@src/components/contact-picker/use-contacts', async (orig) => ({
  ...(await orig<typeof import('@src/components/contact-picker/use-contacts')>()),
  useContacts: () => ({ contacts: [], refetch: () => {} }),
}));
vi.mock('@src/components/conversation/ConversationHeaderSession', () => ({ ConversationHeaderSession: () => null }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn(), openPage: vi.fn() }, currentDock: null }),
}));

import { Conversation, Task, TaskKind } from '@sdk';
import { AskForHelpButton } from '@src/components/help/AskForHelpButton';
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

afterEach(() => {
  cleanup();
  h.byQuery = {};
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
  render(<AskForHelpButton projectId={null} sessionTypeId={null} origin="vibe" />);
  const badge = Number(screen.getByTestId('vibe-assign-task').getAttribute('data-needs-me'));
  render(<MyTasksView pointer={null} />);
  const tab = Number(/Needs you \((\d+)\)/.exec(screen.getByTestId('my-tasks-view').textContent ?? '')?.[1]);

  expect({ badge, tab }).toEqual({ badge: 4, tab: 4 });
});

/**
 * A page on another port asks to use Flowpad: its question covers its own frame, for as long as the server waits for
 * an answer, and nowhere else. (What the server does with the answer: tests/unit/test_page_access.py.)
 */
import { ConnectionManager, dataContext, FlowMessage } from '@sdk';
import { pageAccess, type PageAccessRequest } from '@sdk/apps/page-access';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { PageAccessCard } from '@src/components/page-allow/PageAccessCard';

const h = vi.hoisted(() => ({ ready: true }));
vi.mock('@src/lib/focused-for', () => ({ useReadLongEnough: () => h.ready }));

const ID = '3b241101-e2bb-4255-8caf-4136c566a962';
const asks = (over: Partial<PageAccessRequest> = {}) =>
  ({
    id: ID,
    origin: 'http://localhost:5099',
    path: '/',
    app: '',
    folder: '',
    lasts: 'restart',
    status: 'open',
    times: 1,
    closes_at: new Date(Date.now() + 600_000).toISOString(),
    ...over,
  }) as PageAccessRequest;
const card = () => screen.queryByTestId('page-access-card');
/** The server's message about a page changed: the only thing that says to look again. */
const told = () =>
  act(async () => {
    ConnectionManager.getInstance().emit('on_data_op', `${FlowMessage.type}-${ID}`, 'update', {
      value: { spec_kind: 'page.access_request' },
    } as never);
    await Promise.resolve();
  });

let held: PageAccessRequest[] = [];
beforeEach(() => {
  h.ready = true;
  vi.spyOn(pageAccess, 'list').mockImplementation(() => Promise.resolve(held));
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('asks over the page that asks, and reads the server once however often a page is shown', async () => {
  const shown = render(<PageAccessCard url="http://localhost:5099/dock/x" />);
  await act(async () => {});
  expect(card()).toBeNull();
  shown.unmount();
  render(<PageAccessCard url="http://localhost:5099/" />);
  render(<PageAccessCard url="http://localhost:5100/" />);
  render(<PageAccessCard url="https://example.com/" />);
  expect(pageAccess.list).toHaveBeenCalledTimes(1);

  held = [asks()];
  await told();
  expect(screen.getAllByTestId('page-access-card')).toHaveLength(1);
  expect(card()!.textContent).toContain('“localhost:5099” to use Flowpad');
  expect(card()!.textContent).toContain('until Flowpad restarts');

  held = [asks({ app: 'Sales Desk', lasts: 'removed' })];
  await told();
  expect(card()!.textContent).toContain('“Sales Desk” to use Flowpad');
  expect(card()!.textContent).toContain('remembers your answer until you remove it');

  held = [asks({ folder: '~/dev/desk', lasts: 'removed' })];
  await told();
  expect(card()!.textContent).toContain('“localhost:5099” to use Flowpad');
  expect(card()!.textContent).toContain('every program that runs from ~/dev/desk');
});

it.each([
  ['page-allow-accept', 'approve'],
  ['page-allow-deny', 'reject'],
])('%s answers %s, and the page is there again', async (button, decision) => {
  const decide = vi.spyOn(pageAccess, 'decide').mockImplementation(() => {
    held = [];
    return Promise.resolve(asks());
  });
  held = [asks()];
  render(<PageAccessCard url="http://localhost:5099/" />);
  await told();
  await act(async () => void fireEvent.click(screen.getByTestId(button)));
  expect(decide.mock.calls).toEqual([[ID, decision]]);
  expect(card()).toBeNull();
});

it('goes away when nobody answered in time: the server sends nothing about that', async () => {
  vi.useFakeTimers();
  held = [asks({ closes_at: new Date(Date.now() + 5000).toISOString() })];
  render(<PageAccessCard url="http://localhost:5099/" />);
  await told();
  expect(card()).not.toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(card()).toBeNull();
});

it('hears what changed before the window was connected, once it is', async () => {
  held = [asks()];
  await told();
  render(<PageAccessCard url="http://localhost:5099/" />);
  expect(card()).not.toBeNull();
  held = [];
  await act(async () => void ConnectionManager.getInstance().emit('on_open'));
  expect(card()).toBeNull();
});

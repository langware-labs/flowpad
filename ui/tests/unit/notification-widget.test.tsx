/** The notice of a message's arrival, with what the conversation's app puts in it: App access, answered right there. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { Toaster } from 'sonner';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Conversation, FlowMessage } from '@sdk';
import { pageAccess } from '@sdk/apps/page-access';
import { NotificationWidget } from '@src/components/conversation/NotificationWidget';
import { renderDesktopNotification } from '@src/notifications/renderDesktopNotification';
import { useToastStackStore } from '@src/notifications/toast-stack-store';
import { registerWidget } from '@src/notifications/widget-registry';
import { ME, message, uuid, type Row } from '../support/conversation-screen';
import { runAppIn } from '../support/locked-app';
import { recordRequests, seedBootstrap } from '../utils/dock-loader-harness';

registerWidget('conversation.message', NotificationWidget);

const page = (over = {}) => ({
  id: uuid(900), origin: 'http://localhost:5099', path: '/', app: '', status: 'open', times: 1,
  asked_at: '2026-01-01T09:00:00Z', closes_at: new Date(Date.now() + 600_000).toISOString(), ...over,
});
let ids = 0;
let live: ReturnType<typeof page>[] | null;
let at: number;

/** A page asked: its message arrived in the App access conversation. */
async function asks(conversation: Partial<Row> = {}) {
  const talk = { id: uuid(++ids), type: Conversation.type, title: 'App access', channel: 'app_access', channel_spec: { name: 'app_access', app: 'conversation-app-access' }, ...conversation };
  const row = { ...message(uuid(++ids), 'localhost:5099 asks to use Flowpad', { value: { spec_kind: 'page.access_request', ...page() } }), type: FlowMessage.type, conversation_id: talk.id };
  recordRequests([
    (req) => {
      if (req.path.endsWith(`/conversation/${talk.id}`)) return talk;
      if (req.path.endsWith(`/flow_message/${row.id}`)) return row;
      return req.method === 'GET' ? [] : {};
    },
  ]);
  const router = createMemoryRouter([{ path: '*', element: <Toaster /> }]);
  render(<QueryClientProvider client={new QueryClient()}><RouterProvider router={router} /></QueryClientProvider>);
  act(() => renderDesktopNotification({
    notify_type: 'message', title: 'Flowpad', body: row.text as string,
    click_target: { view_type: 'conversation', pointer: talk.id },
    about: { kind: 'conversation.message', conversation: talk.id, message: row.id },
  }));
  await waitFor(() => expect(document.querySelector('[data-testid="notification-widget"]')).not.toBeNull());
}
const button = (id: string) => document.querySelector<HTMLButtonElement>(`[data-testid="notification-app-${id}"]`);
const canPress = (id: string) => !!button(id) && !button(id)!.matches(':disabled');
const words = () => document.querySelector('[data-testid="notification-widget"]')?.textContent ?? '';

/** A second and a bit goes by: long enough to have read what lies still. */
const aSecondGoesBy = () => act(() => void vi.advanceTimersByTime(1200));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'performance'], shouldAdvanceTime: true });
  seedBootstrap({ user: { id: ME, name: 'Me' } });
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }));
  vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  // Laid out by hand: the notice lies at `at`, with nothing over it.
  document.elementFromPoint = () => document.querySelector('[data-testid="notification-widget"] fieldset');
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(() => ({ x: 0, y: at, width: 10, height: 10 }) as DOMRect);
  useToastStackStore.setState({ ids: [] });
  [live, at] = [[page()], 0];
  vi.spyOn(pageAccess, 'list').mockImplementation(async () => live);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete (document as Partial<Document>).elementFromPoint; // jsdom has none
});

it('App access is answered in the notice, once it was read where it lies', async () => {
  await asks();
  await runAppIn('conversation-app-notification');
  await waitFor(() => expect([!!button('approve'), !!button('reject')]).toEqual([true, true]));
  expect(words()).toContain('it can do anything you can do here');
  expect([button('approve')!.dataset.tone, button('reject')!.dataset.tone]).toEqual(['good', 'bad']);
  expect([canPress('approve'), canPress('reject')], 'nobody read it yet').toEqual([false, false]);
  aSecondGoesBy();
  expect(canPress('approve')).toBe(true);
  at = 40;
  await waitFor(() => expect(canPress('approve'), 'it moved: what lies there now was not read there').toBe(false));
  aSecondGoesBy();
  expect(canPress('approve')).toBe(true);
  const decide = vi.spyOn(pageAccess, 'decide').mockResolvedValue(page({ status: 'approved' }));
  fireEvent.click(button('approve')!);
  await waitFor(() => expect(decide.mock.calls).toEqual([[uuid(900), 'approve']]));
});

it('says what became of a page that waits no more, and offers nothing', async () => {
  live = [page({ status: 'rejected' })];
  await asks();
  await runAppIn('conversation-app-notification');
  await waitFor(() => expect(words()).toBe('No access · You rejected it'));
  expect(document.querySelectorAll('[data-testid="notification-widget"] button')).toHaveLength(0);
});

it('a plain conversation adds nothing to its notice', async () => {
  await asks({ channel: null, channel_spec: null });
  expect(document.querySelector('iframe')).toBeNull();
  expect(words()).toBe('');
  expect(document.querySelector('[data-testid="notification-dismiss"]')).not.toBeNull();
});

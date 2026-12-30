/**
 * A widget in a notification, as the notification layer sees one: whatever is registered for what it is `about`.
 * How long the toast stays is decided here (jsdom has no sonner clock to wait for): what is asked of sonner is recorded.
 */
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { registerWidget, type NotificationWidgetProps, type WidgetState } from '@src/notifications/widget-registry';

const sonner = vi.hoisted(() => ({ custom: vi.fn(), dismiss: vi.fn() }));
vi.mock('sonner', () => ({ toast: sonner, Toaster: () => null }));
const { notify } = await import('@src/notifications/notify');
const { useToastStackStore } = await import('@src/notifications/toast-stack-store');

const said = new Map<string, NotificationWidgetProps['onState']>();
registerWidget('test.thing', ({ about, actions, onState }) => {
  if (about.id === 'broken') throw new Error('a bug in the widget');
  said.set(about.id, onState);
  return <p data-testid="mine">{actions}</p>;
});
const says = (id: string, state: Partial<WidgetState>) =>
  act(() => said.get(id)!({ shows: true, asks: false, held: false, ...state }));
const wait = (ms: number) => act(() => void vi.advanceTimersByTime(ms));
const closed = () => sonner.dismiss.mock.calls.map(([id]) => id);

function arrives(id: string, kind = 'test.thing') {
  act(() => void notify.info({ id, title: id, about: { kind, id }, actions: [{ label: 'Open', href: '/x' }] }));
  const element = (sonner.custom.mock.calls.findLast(([, how]) => how.id === id)![0] as (id: string) => React.ReactElement)(id);
  const { container } = render(<li data-sonner-toast="" data-expanded="false">{element}</li>);
  return {
    toast: container.querySelector<HTMLElement>('[data-sonner-toast]')!,
    has: (testId: string) => !!container.querySelector(`[data-testid="${testId}"]`),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'performance'] });
  useToastStackStore.setState({ ids: [] });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  sonner.custom.mockClear();
  sonner.dismiss.mockClear();
});

describe('a notification with a widget', () => {
  it('is a plain one until the widget shows something, and when nothing is registered or it breaks', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    for (const { has } of [arrives('a'), arrives('b', 'another.kind'), arrives('broken')])
      expect([has('notification-action-0'), has('notification-dismiss')]).toEqual([true, true]);
    expect(sonner.custom.mock.calls.map(([, how]) => how.duration), "sonner's own time").toEqual([6000, 6000, 6000]);
    wait(60_000);
    expect(closed()).toEqual([]);
    vi.mocked(console.error).mockRestore();
  });

  it('with something to press stays 10 seconds, Open is quiet and Dismiss is gone', () => {
    const { has } = arrives('a');
    says('a', { asks: true });
    expect(sonner.custom.mock.lastCall![1].duration, 'sonner closes it no more').toBe(Infinity);
    expect([has('notification-action-quiet'), has('notification-action-0'), has('notification-dismiss')]).toEqual([true, false, false]);
    wait(9_900);
    expect(closed()).toEqual([]);
    wait(200);
    expect(closed()).toEqual(['a']);
  });

  it('with nothing to press stays 6 seconds from when that is so', () => {
    const { has } = arrives('a');
    says('a', { asks: true });
    wait(9_000);
    says('a', {});
    expect(has('notification-dismiss')).toBe(true);
    wait(5_900);
    expect(closed()).toEqual([]);
    wait(200);
    expect(closed()).toEqual(['a']);
  });

  it('waits under the pointer, and while the person is in the middle of it', () => {
    const { toast } = arrives('a');
    says('a', { asks: true });
    wait(8_000);
    toast.dataset.expanded = 'true';
    wait(60_000);
    toast.dataset.expanded = 'false';
    wait(1_000);
    says('a', { asks: true, held: true });
    wait(60_000);
    expect(closed()).toEqual([]);
    says('a', { asks: true });
    wait(9_900);
    expect(closed(), 'a press that failed is read: the time starts over').toEqual([]);
    wait(200);
    expect(closed()).toEqual(['a']);
  });

  it('runs nothing in a hidden window: a message reaches every one of them', () => {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    const { has } = arrives('a');
    expect([has('mine'), has('notification-dismiss')]).toEqual([false, true]);
    hidden.mockReturnValue(false);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    says('a', { asks: true });
    hidden.mockReturnValue(true);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    wait(60_000);
    expect([has('mine'), closed()], 'it waits for the person to come back').toEqual([false, []]);
    hidden.mockRestore();
  });

  it('runs only in the three toasts on screen; one that waits behind them goes in its time', () => {
    const toasts = ['a', 'b', 'c'].map((id) => arrives(id));
    says('a', { asks: true });
    toasts.push(arrives('d'));
    expect(toasts.map(({ has }) => has('mine'))).toEqual([false, true, true, true]);
    wait(6_100);
    expect(closed()).toEqual(['a']);
  });
});

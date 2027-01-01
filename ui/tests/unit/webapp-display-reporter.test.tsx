/**
 * The display forwards EVERY report its own frame's reporter posts — settled or not — with the served
 * document's `load_id` verbatim; a report from any other window is ignored. Recovery is the backend's.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ServedApp, WebAppLifecycle } from '@sdk';
import { PAGE_REPORT, WebappDisplay } from '@src/components/webapp-display/WebappDisplay';
import type { AppLifecycle } from '@src/components/webapp-display/useAppLifecycle';

const SRC = 'about:blank#reporter-app';
const endpoint = { id: 'ep-1' } as unknown as ServedApp;

function lifecycleOf(state: WebAppLifecycle['state']): AppLifecycle {
  return {
    app: null,
    record: { state } as WebAppLifecycle,
    loading: false,
    notFound: false,
    showable: state === 'up' || state === 'degraded',
    questionId: null,
    settleQuestion: () => {},
    fixIt: async () => {},
    stop: async () => {},
    reportPage: vi.fn(() => Promise.resolve(null)),
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const wrap = (node: ReactNode) => <QueryClientProvider client={client}>{node}</QueryClientProvider>;

const frame = () => document.querySelector<HTMLIFrameElement>(`iframe[src="${SRC}"]`)!;
const post = (data: unknown, source: unknown) =>
  act(() => {
    window.dispatchEvent(new MessageEvent('message', { data, source: source as Window }));
  });

it('forwards every report of its own frame with its load_id, settled or not', () => {
  const lifecycle = lifecycleOf('up');
  render(<WebappDisplay endpoint={endpoint} src={SRC} lifecycle={lifecycle} />);
  const guest = frame().contentWindow;
  const errors = [{ source: 'page', text: 'TypeError: x is undefined' }];
  post({ type: PAGE_REPORT, errors, settled: false, load_id: 'load-1' }, guest);
  post({ type: PAGE_REPORT, errors, settled: true, load_id: 'load-1' }, guest);
  expect(lifecycle.reportPage).toHaveBeenNthCalledWith(1, endpoint, errors, false, 'load-1');
  expect(lifecycle.reportPage).toHaveBeenNthCalledWith(2, endpoint, errors, true, 'load-1');
});

it('ignores a report from any other window', () => {
  const lifecycle = lifecycleOf('up');
  render(<WebappDisplay endpoint={endpoint} src={SRC} lifecycle={lifecycle} />);
  post({ type: PAGE_REPORT, errors: [], settled: true, load_id: 'load-1' }, window);
  post({ type: PAGE_REPORT, errors: [], settled: true, load_id: 'load-1' }, null);
  expect(lifecycle.reportPage).not.toHaveBeenCalled();
});

it('the frame is shown iff the record is showable; degraded keeps it under a banner', () => {
  const view = render(wrap(<WebappDisplay endpoint={endpoint} src={SRC} lifecycle={lifecycleOf('starting')} />));
  expect(screen.queryByTestId('webapp-display')).not.toBeInTheDocument();
  expect(screen.getByTestId('app-lifecycle-panel')).toBeInTheDocument();
  view.rerender(wrap(<WebappDisplay endpoint={endpoint} src={SRC} lifecycle={lifecycleOf('degraded')} />));
  expect(screen.getByTestId('webapp-display')).toBeInTheDocument();
  expect(screen.getByTestId('app-lifecycle-degraded')).toBeInTheDocument();
});

/** How often a frame is sent to `src`: each is one request for the page. */
function countLoads(src: string) {
  const real = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'src')!;
  let loads = 0;
  vi.spyOn(HTMLIFrameElement.prototype, 'src', 'set').mockImplementation(function (this: HTMLIFrameElement, value) {
    if (value === src) loads += 1;
    real.set!.call(this, value);
  });
  return () => loads;
}

it('loads the page once when the app first comes up, and again each time it comes back', () => {
  const src = 'about:blank#first-load';
  const loads = countLoads(src);
  const show = (state: WebAppLifecycle['state']) =>
    wrap(<WebappDisplay endpoint={endpoint} src={src} lifecycle={lifecycleOf(state)} />);

  const view = render(show('starting'));
  expect(loads()).toBe(0);
  view.rerender(show('up'));
  expect(loads(), 'a second request aborts the first').toBe(1);

  view.rerender(show('degraded'));
  expect(loads()).toBe(1);
  view.rerender(show('up'));
  expect(loads(), 'the broken page is loaded again').toBe(2);

  // The frame is kept when its display goes: one that finds it must not show what it last loaded.
  view.unmount();
  const reopened = render(show('starting'));
  reopened.rerender(show('up'));
  expect(loads(), 'a kept frame is loaded again').toBe(3);
});

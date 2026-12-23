/**
 * Regression guards for warm return from Home to a parked micro-app (`S2 dev-ok`):
 *  1. PersistentIframe must reveal a parked frame immediately without a 200ms fade transition.
 *  2. PrimaryContentProvider + useAfterPrimaryContent + useLazyAsset latch once primary content has
 *     painted: a later pending read never re-renders them.
 *  3. Home and the dock share one shell route.
 *
 * Breadcrumb: breadcrumb.test.warm_return_shell_stability.rules (docs/breadcrumbs/warm_return_shell_stability.md)
 */
// tag[breadcrumb.test.warm_return_shell_stability.rules]
import '@testing-library/jest-dom/vitest';
import React from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createMemoryRouter, matchRoutes, Outlet, RouterProvider, useLocation, useSearchParams } from 'react-router';
import { router } from '@src/router';
import PersistentIframe from '@src/components/persistent-iframe';
import {
  PrimaryContentNavigation,
  PrimaryContentProvider,
  PrimaryContentRegion,
  useAfterPrimaryContent,
  usePrimaryContentPending,
} from '@sdk/react/primary-content';
import { LazyAsset } from '@sdk/lazy';
import { useLazyAsset } from '@sdk/react/hooks/useLazyAsset';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('warm return shell stability (S2 dev-ok)', () => {
  it('reveals a parked PersistentIframe immediately without a 200ms transition class', () => {
    const src = 'about:blank#warm-return-instant';
    const first = render(<PersistentIframe src={src} />);
    const iframe = document.querySelector<HTMLIFrameElement>(`iframe[src="${src}"]`)!;
    expect(iframe).toBeTruthy();

    act(() => {
      iframe.dispatchEvent(new Event('load'));
    });

    // Park the frame (navigating away to Home), then return to the warm app.
    first.unmount();
    render(<PersistentIframe src={src} />);

    // SHOWN_CLASS is applied to the iframe's direct container inside the fixed portal.
    const container = iframe.parentElement!;
    expect(container.className).not.toMatch(/duration-200/);
    expect(container.className).not.toMatch(/transition-\[opacity/);
  });

  it('keeps readiness latched: navigating to a page that loads does not re-render latched consumers', async () => {
    let renders = 0;
    const seen: boolean[] = [];

    const ChromeConsumer = React.memo(function ChromeConsumer() {
      renders += 1;
      seen.push(useAfterPrimaryContent());
      useLazyAsset(LazyAsset.Status, undefined, { enabled: false, priority: 'background' });
      return null;
    });
    // As the app tells it (`App`).
    const Navigation = () => <PrimaryContentNavigation navigationKey={useLocation().key} />;
    // A page whose address says whether it is still reading.
    function Page() {
      usePrimaryContentPending(useSearchParams()[0].has('loading'));
      return null;
    }
    const shell = (
      <PrimaryContentProvider>
        <Navigation />
        <ChromeConsumer />
        <PrimaryContentRegion>
          <Outlet />
        </PrimaryContentRegion>
      </PrimaryContentProvider>
    );
    const app = createMemoryRouter([
      { element: shell, children: [{ path: '/', element: <Page /> }, { path: '/dock', element: <Page /> }] },
    ]);
    const painted = () =>
      act(async () => {
        for (let i = 0; i < 4; i++) await new Promise((resolve) => requestAnimationFrame(resolve));
      });

    render(<RouterProvider router={app} />);
    await painted();
    expect(seen.at(-1)).toBe(true);
    const rendersAfterInitialLatch = renders;

    for (const to of ['/dock?loading', '/dock', '/']) {
      await act(() => app.navigate(to));
      await painted();
    }

    expect(renders).toBe(rendersAfterInitialLatch);
  });

  it('keeps Home and the dock under one shell route', () => {
    const chain = (path: string) => matchRoutes(router.routes, path)!.map((match) => match.route);
    const home = chain('/');
    const dock = chain('/dock/app/micro_app-1');
    // Root, AgentLayout, FlowPage: the same route objects, so nothing remounts between them.
    expect(home.slice(0, 3)).toEqual(dock.slice(0, 3));
  });
});

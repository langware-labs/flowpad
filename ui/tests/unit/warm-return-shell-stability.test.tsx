/**
 * Regression guards for warm return from Home to a parked micro-app (`S2 dev-ok`):
 *  1. PersistentIframe must reveal a parked frame immediately without a 200ms fade transition.
 *  2. PrimaryContentProvider + useAfterPrimaryContent must keep one readiness store and never
 *     re-render latched chrome consumers when the route changes.
 *  3. useLazyAsset inside PrimaryContentProvider must latch once primary content has painted
 *     and never drop back to unready / re-trigger on subsequent route changes.
 *
 * Breadcrumb: breadcrumb.test.warm_return_shell_stability.rules (docs/breadcrumbs/warm_return_shell_stability.md)
 */
import '@testing-library/jest-dom/vitest';
import React from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import PersistentIframe from '@src/components/persistent-iframe';
import {
  PrimaryContentProvider,
  useAfterPrimaryContent,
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

  it('keeps PrimaryContentProvider readiness latched without re-rendering useAfterPrimaryContent consumers on navigation', () => {
    vi.useFakeTimers();
    let renders = 0;
    const seen: boolean[] = [];

    const ChromeConsumer = React.memo(function ChromeConsumer() {
      renders += 1;
      const ready = useAfterPrimaryContent();
      seen.push(ready);
      return <div data-testid="chrome-ready">{String(ready)}</div>;
    });

    const { rerender } = render(
      <PrimaryContentProvider navigationKey="/dock/app/micro_app-1">
        <ChromeConsumer />
      </PrimaryContentProvider>,
    );

    // Flush the 2-rAF initial primary-content paint barrier.
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(seen.at(-1)).toBe(true);
    const rendersAfterInitialLatch = renders;

    // Navigate to Home and back to the warm app.
    rerender(
      <PrimaryContentProvider navigationKey="/">
        <ChromeConsumer />
      </PrimaryContentProvider>,
    );
    act(() => {
      vi.advanceTimersByTime(100);
    });

    rerender(
      <PrimaryContentProvider navigationKey="/dock/app/micro_app-1">
        <ChromeConsumer />
      </PrimaryContentProvider>,
    );
    act(() => {
      vi.advanceTimersByTime(100);
    });

    // Must never drop back to false or re-render the latched consumer across navigations.
    expect(seen.slice(rendersAfterInitialLatch)).toEqual([]);
    expect(renders).toBe(rendersAfterInitialLatch);
  });

  it('does not re-render useLazyAsset consumers when PrimaryContentProvider navigates', () => {
    vi.useFakeTimers();

    let renders = 0;
    const AssetConsumer = React.memo(function AssetConsumer() {
      renders += 1;
      useLazyAsset(LazyAsset.Status, undefined, { enabled: false, priority: 'background' });
      return <div data-testid="lazy-asset">ok</div>;
    });

    const { rerender } = render(
      <PrimaryContentProvider navigationKey="/dock/app/micro_app-1">
        <AssetConsumer />
      </PrimaryContentProvider>,
    );

    act(() => {
      vi.advanceTimersByTime(100);
    });
    const rendersAfterInitialLatch = renders;

    rerender(
      <PrimaryContentProvider navigationKey="/">
        <AssetConsumer />
      </PrimaryContentProvider>,
    );
    act(() => {
      vi.advanceTimersByTime(100);
    });

    rerender(
      <PrimaryContentProvider navigationKey="/dock/app/micro_app-1">
        <AssetConsumer />
      </PrimaryContentProvider>,
    );
    act(() => {
      vi.advanceTimersByTime(100);
    });

    expect(renders).toBe(rendersAfterInitialLatch);
  });
});

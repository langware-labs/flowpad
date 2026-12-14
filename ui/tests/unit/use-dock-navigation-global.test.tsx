// Regression guard (qa-20261126-183641 / terminal_links.md.ts):
// Rule: window.navigation must only be published in a commit-phase layout effect
// after React Router's useNavigate() layout effect activates activeRef. Never
// publish it during render (useMemo), or initial/suspended renders expose a
// navigate() that silently drops navigations.
import React, { Suspense } from 'react';
import { act, render } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DockPointerData, ViewType } from '@sdk';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

describe('useDockNavigation global publication', () => {
  afterEach(() => {
    delete (window as Record<string, unknown>).navigation;
    vi.restoreAllMocks();
  });

  it('does not clobber window.navigation with an uncommitted navigate() when a child suspends', async () => {
    const neverResolving = new Promise<void>(() => {});
    let showSuspendedChild = false;
    let triggerRerender: (() => void) | null = null;

    function SuspendedChild() {
      useDockNavigation();
      throw neverResolving;
    }

    function Root() {
      useDockNavigation();
      const [, setTick] = React.useState(0);
      triggerRerender = () => setTick((n) => n + 1);
      return (
        <div>
          {showSuspendedChild && (
            <Suspense fallback={null}>
              <SuspendedChild />
            </Suspense>
          )}
        </div>
      );
    }

    const router = createMemoryRouter(
      [{ path: '*', element: <Root /> }],
      { initialEntries: ['/dock/shell/shell-initial?viewMode=advanced'] },
    );

    render(<RouterProvider router={router} />);
    expect((window as Record<string, unknown>).navigation).toBeDefined();

    // Now render a child that calls useDockNavigation() and suspends before commit.
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    showSuspendedChild = true;
    await act(async () => {
      triggerRerender?.();
    });

    // window.navigation must still invoke a committed navigate() and change the route.
    await act(async () => {
      (window as unknown as { navigation: { openDock: (p: DockPointerData) => void } }).navigation.openDock(
        new DockPointerData(ViewType.SHELL, 'shell-target'),
      );
    });

    expect(router.state.location.pathname).toContain('shell-target');
    expect(
      warnSpy.mock.calls.some((args) => String(args[0]).includes('You should call navigate() in a React.useEffect()')),
    ).toBe(false);
  });

  it('does not publish window.navigation before initial commit when the component suspends', () => {
    const neverResolving = new Promise<void>(() => {});

    function SuspendedRoot() {
      useDockNavigation();
      throw neverResolving;
    }

    const router = createMemoryRouter(
      [
        {
          path: '*',
          element: (
            <Suspense fallback={null}>
              <SuspendedRoot />
            </Suspense>
          ),
        },
      ],
      { initialEntries: ['/dock/shell/shell-initial?viewMode=advanced'] },
    );

    render(<RouterProvider router={router} />);
    expect((window as Record<string, unknown>).navigation).toBeUndefined();
  });
});

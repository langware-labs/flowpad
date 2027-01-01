/**
 * `useNavigationActions`: a handle for chrome that navigates on click and draws nothing about the address. It stays
 * the same object across navigations, never redraws its caller, and always acts on the address the browser is at.
 */
import { act, render } from '@testing-library/react';
import { memo } from 'react';
import { createBrowserRouter, Outlet, RouterProvider } from 'react-router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ViewMode } from '@src/contexts/view-mode-context';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';

const FIRST = '/dock/preferences';
const SECOND = '/dock/tasks/all';
const at = (url: string) => DockPointer.fromUrl(url);

let router: ReturnType<typeof createBrowserRouter>;
let handles: NavigationActions[];

beforeEach(() => {
  window.history.replaceState(null, '', FIRST);
  handles = [];
  const Chrome = memo(function Chrome() {
    handles.push(useNavigationActions());
    return null;
  });
  const shell = (
    <>
      <Chrome />
      <Outlet />
    </>
  );
  router = createBrowserRouter([{ element: shell, children: [{ path: '*', element: null }] }]);
  render(<RouterProvider router={router} />);
});

afterEach(() => {
  router.dispose();
  NavigationActions.resetPendingNavigationForTests();
  window.history.replaceState(null, '', '/');
});

const path = () => window.location.pathname;
const pushes = () => {
  const count = { value: 0 };
  router.subscribe((state) => {
    if (state.navigation.state === 'idle') count.value += 1;
  });
  return count;
};

describe('useNavigationActions', () => {
  it('goes back to a dock the user has left, with the handle it was first given', async () => {
    const [handle] = handles;
    await act(async () => handle.openDock(at(SECOND)));
    expect(path()).toBe(SECOND);
    await act(async () => handle.openDock(at(FIRST)));
    expect(path()).toBe(FIRST);
  });

  it('opening the dock already on screen navigates nowhere', async () => {
    await act(async () => handles[0].openDock(at(SECOND)));
    const seen = pushes();
    await act(async () => handles[0].openDock(at(SECOND)));
    expect(seen.value).toBe(0);
  });

  it('does not redraw its caller when the address changes', async () => {
    const before = handles.length;
    await act(async () => handles[0].openDock(at(SECOND)));
    await act(async () => handles[0].openDock(at(FIRST)));
    expect(handles).toHaveLength(before);
  });

  it('its methods work on the live address: closing the dock lands on the root', async () => {
    await act(async () => handles[0].openDock(at(SECOND)));
    await act(async () => handles[0].openDock(null));
    expect(path()).toBe('/');
  });

  it('knows a navigation is on its way before the browser has moved', async () => {
    const session = new DockPointer(ViewType.SHELL, 'agentic_process-024a9d07-6b07-4ab8-bd0b-9a41a133caee');
    await act(async () => {
      handles[0].openDock(session.withViewMode(ViewMode.Standard));
      expect(handles[0].here.pointer).toBe(session.pointer);
    });
  });
});

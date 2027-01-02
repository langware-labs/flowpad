import { followInput, resetNavigationCauseForTests } from '@sdk';
import { act, render } from '@testing-library/react';
import { createBrowserRouter, RouterProvider } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { currentNavigation, resetNavigationForTests } from '@src/navigation/tab-switch-state';
import { NotificationCommandBridge } from '@src/notifications/command-bridge';
import { navigateTo } from '@src/notifications/commands';

vi.mock('@src/hooks/use-resume-in-terminal', () => ({ useResumeInTerminal: () => ({ resumeInTerminal: vi.fn() }) }));

afterEach(() => {
  resetNavigationForTests();
  resetNavigationCauseForTests();
  NavigationActions.resetPendingNavigationForTests();
});

it('a link clicked on a toast opens like any click, and says it was the toast', async () => {
  followInput();
  const router = createBrowserRouter([{ path: '*', element: <NotificationCommandBridge /> }]);
  render(<RouterProvider router={router} />);
  document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));

  await act(() => Promise.resolve(navigateTo('/dock/preferences')));

  expect(window.location.pathname).toBe('/dock/preferences');
  expect(currentNavigation().cause).toMatchObject({ actor: 'user', trigger: 'toast' });
});

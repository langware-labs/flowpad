/**
 * The rail, on the real router: with an automation (or a calendar entry) open, a click on the rail entry goes back
 * to its list. The rail's entries keep their identity across such a navigation (same title, same active entry), so
 * the button must not hold on to where the app was when it was last drawn.
 */
import '@src/i18n-init';
import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { createBrowserRouter, RouterProvider } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import apiClient from '@sdk/client';
import { SidebarProvider } from '@src/components/ui/sidebar';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';

vi.mock('@src/components/theme-toggle/theme-toggle', () => ({ ThemeToggle: () => null }));
vi.mock('@src/components/floating-chat', () => ({ FlowpadAssistantButton: () => null }));
vi.mock('@src/pages/flow-page/content-panel/user-dropdown/user-dropdown', () => ({ UserDropdown: () => null }));
vi.mock('@src/components/collapsed-sidebar/OrgTeamsButton', () => ({ OrgTeamsButton: () => null }));

import { CollapsedSidebar, RailEntriesProvider } from '@src/components/collapsed-sidebar/collapsed-sidebar';

function Shell() {
  return (
    <SidebarProvider>
      <RailEntriesProvider>
        <CollapsedSidebar />
      </RailEntriesProvider>
    </SidebarProvider>
  );
}

// The rail's own lists (needs you, unread, today) have loaded, as in a running app: empty.
beforeEach(() => {
  vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
});

afterEach(() => {
  vi.restoreAllMocks();
  NavigationActions.resetPendingNavigationForTests();
  window.history.replaceState(null, '', '/');
});

const here = () => `${window.location.pathname}${window.location.search}`;

describe('a rail entry clicked while one of its items is open', () => {
  it.each([
    ['automations', 'trigger'],
    ['calendar', 'entry'],
  ])('%s: returns to the list', async (id, param) => {
    window.history.replaceState(null, '', '/dock/preferences');
    const router = createBrowserRouter([{ path: '/dock/:viewType/*', element: <Shell /> }]);
    const { container } = render(<RouterProvider router={router} />);
    const clickRail = () => act(async () => void fireEvent.click(container.querySelector(`[data-rail-item="${id}"]`)!));

    // From the rail, so the list's address carries everything the app puts on it (scope, page key).
    await clickRail();
    await waitFor(() => expect(window.location.pathname).toBe(`/dock/${id}`));
    const list = here();

    const item = DockPointer.fromUrl(list).withOption(param, 'one').toUrl();
    await act(() => router.navigate(item));
    expect(here()).toBe(item);

    await clickRail();
    await waitFor(() => expect(here()).toBe(list));
    router.dispose();
  });
});

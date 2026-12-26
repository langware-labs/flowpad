import { cleanup, fireEvent, render, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PageId, RuntimeKind } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { mobilePanel, MobileNavigation } from '@src/components/phone-shell/MobileNavigation';
import { PlaceBadge, placeBar } from '@src/components/phone-shell/PlaceBadge';
import { ViewType } from '@src/types/ViewType';
import { mockMobile } from '../utils/test-utils';

const openDock = vi.fn();
let currentDock: DockPointer;
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock, navigation: { openDock } }),
  useNavigationActions: () => ({ openDock }),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('opens Chats on the current tab, keeping the address usable after refresh', () => {
  currentDock = DockPointer.forCalendar(null, { view: 'day' });
  const screen = within(render(<MobileNavigation />).container);
  fireEvent.click(screen.getByRole('button', { name: 'Chats' }));
  const dest = openDock.mock.calls[0][0] as DockPointer;
  expect(dest.tabHash).toBe(currentDock.tabHash);
  expect(mobilePanel(dest)).toBe('chats');
  expect(dest.options?.view).toBe('day');
  expect(currentDock.options?.mobilePanel).toBeUndefined();
});

it('keeps machine-only destinations off the Hub', () => {
  currentDock = DockPointer.forStreamInbox().withPage(PageId.HUB);
  const screen = within(render(<MobileNavigation />).container);
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual([
    expect.any(String), // the place
    'Stream Inbox',
    'Tasks',
    'Machines',
    'More',
  ]);
  fireEvent.click(screen.getByRole('button', { name: 'Tasks' }));
  expect(openDock).toHaveBeenLastCalledWith(expect.objectContaining({ page: PageId.HUB, viewType: ViewType.MY_TASKS }));
  expect(mobilePanel(currentDock.withOption('mobilePanel', 'chats'))).toBeNull();
});

it('the badge names the place, wears its color, and loses both when the machine is closed to writing', () => {
  const kinds = [RuntimeKind.HUB, RuntimeKind.AGENT, RuntimeKind.SANDBOX, RuntimeKind.DESKTOP];
  expect(new Set(kinds.map((kind) => placeBar({ kind }).className)).size).toBe(kinds.length);
  const badge = (closed: boolean) => {
    const { container } = render(<PlaceBadge place={{ kind: RuntimeKind.DESKTOP, name: "Noa's MacBook", closed }} />);
    expect(container.textContent).toBe("Noa's MacBook");
    return container.querySelector('.mobile-place-disc')!.className;
  };
  expect(badge(false)).not.toBe(badge(true));
  expect(placeBar({ kind: RuntimeKind.DESKTOP, closed: true })).toMatchObject({ 'data-closed': true });
  expect(render(<PlaceBadge place={{ kind: RuntimeKind.HUB }} />).container.textContent).toBe('Cloud');
});

it.each([
  [true, false, false],
  [false, true, true],
])('electron %s keeps the CSS and input policy aligned', async (electron, phone, layout) => {
  vi.resetModules();
  vi.stubGlobal('electronAPI', electron ? {} : undefined);
  mockMobile(true);
  const { desktopShell, isMobile, useIsMobile, submitOnEnter } = await import('@src/hooks/use-mobile');
  function Layout() {
    return <span>{String(useIsMobile())}</span>;
  }
  expect(render(<Layout />).container.textContent).toBe(String(layout));
  expect(desktopShell).toBe(electron);
  expect(isMobile()).toBe(phone);
  expect(submitOnEnter({ key: 'Enter', shiftKey: false })).toBe(!phone);
});

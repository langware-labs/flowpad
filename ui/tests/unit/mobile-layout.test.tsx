import { cleanup, fireEvent, render, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PageId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { mobilePanel, MobileNavigation } from '@src/components/phone-shell/MobileNavigation';
import { ViewType } from '@src/types/ViewType';
import { mockMobile } from '../utils/test-utils';

const openDock = vi.fn();
let currentDock: DockPointer;
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock, navigation: { openDock } }),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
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
  expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Stream Inbox', 'Tasks', 'More']);
  fireEvent.click(screen.getByRole('button', { name: 'Tasks' }));
  expect(openDock).toHaveBeenLastCalledWith(expect.objectContaining({ page: PageId.HUB, viewType: ViewType.MY_TASKS }));
  expect(mobilePanel(currentDock.withOption('mobilePanel', 'chats'))).toBeNull();
});

it.each([
  [false, false, true, false],
  [true, true, false, false],
  [true, false, true, true],
])('preview %s, electron %s keeps the CSS and input policy aligned', async (preview, electron, phone, layout) => {
  vi.resetModules();
  vi.stubEnv('VITE_MOBILE_LAYOUT', String(preview));
  vi.stubGlobal('electronAPI', electron ? {} : undefined);
  mockMobile(true);
  const { desktopShell, isMobile, useMobileLayout, submitOnEnter } = await import('@src/hooks/use-mobile');
  function Layout() {
    return <span>{String(useMobileLayout())}</span>;
  }
  expect(render(<Layout />).container.textContent).toBe(String(layout));
  expect(desktopShell).toBe(electron);
  expect(isMobile()).toBe(phone);
  expect(submitOnEnter({ key: 'Enter', shiftKey: false })).toBe(!phone);
});

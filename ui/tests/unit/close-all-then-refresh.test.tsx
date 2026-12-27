/**
 * Close all, then refresh at once: the tabs stay on the strip until the URL has left
 * them. An empty strip over the old URL is what a refresh turns back into an open tab.
 *
 * Real strip, close flow and NavigationActions; only the router's `navigate` is held.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ContextEntitiesEnum, dataContext, dataManager, Project, Tab, tabManager, TypeId, type TabRow } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';

const PROJECT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01';
const SHELLS = ['5e11aaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '5e11bbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'];
const shellDock = (id: string) => DockPointer.fromTabHash(`shell|shell-${id}`)!;

let arrive: (url: string) => void;
const navigate = vi.fn(
  () =>
    new Promise<void>((resolve) => {
      arrive = (url) => {
        window.history.pushState({}, '', url);
        resolve();
      };
    }),
);

vi.mock('@src/navigation/useDockNavigation', () => ({
  useCurrentDock: () => shellDock(SHELLS[0]),
  useDockNavigation: () => ({ navigation: new NavigationActions(navigate), currentDock: shellDock(SHELLS[0]) }),
}));
vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigation: () => ({ location: undefined, state: 'idle' }),
}));
vi.mock('@src/tabs/useTerminalStripController', () => ({
  useTerminalStripController: () => ({ tabsProjectId: PROJECT, newTabMenuItems: [], trailing: null, modals: null }),
}));

import { UnifiedTabStrip } from '@src/pages/flow-page/content-panel/unified-tab-strip';

const rows = SHELLS.map(
  (id, i) =>
    ({
      id: id.replace('5e11', 'aaaa'),
      pointer: `shell|shell-${id}`,
      target_type: 'shell',
      target_id: id,
      project_id: PROJECT,
      name: `Tab ${i}`,
      icon_key: 'shell',
      worktree: false,
      tab_order: i,
      last_active_at: 1000,
      status: 'ready',
      is_disabled: false,
    }) as TabRow,
);

beforeEach(async () => {
  window.history.pushState({}, '', shellDock(SHELLS[0]).toUrl());
  vi.spyOn(Tab, 'previewClose').mockResolvedValue([]);
  vi.spyOn(Tab, 'listAll').mockResolvedValue([]);
  tabManager.adoptGlobal(rows);
  dataManager.updateEntityFromJson<Project>(new Project({ id: PROJECT, name: 'Project' }) as never);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, new TypeId(Project.type, PROJECT));
});

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  navigate.mockClear();
  NavigationActions.resetPendingNavigationForTests();
  resetTabContentLifecycleForTests();
  tabManager.adoptGlobal([]);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, null);
});

async function closeAll() {
  const closeMany = vi.spyOn(Tab, 'closeManyByIds').mockResolvedValue([]);
  render(<UnifiedTabStrip />);
  fireEvent.click(screen.getByTestId('close-all-tabs-button'));
  await vi.waitFor(() => expect(navigate).toHaveBeenCalled());
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return closeMany;
}

it('closes the tabs only once the URL has left them', async () => {
  const closeMany = await closeAll();
  expect(closeMany).not.toHaveBeenCalled();
  expect(screen.queryByText('Tab 0')).not.toBeNull();

  act(() => arrive('/'));

  await vi.waitFor(() => expect(closeMany).toHaveBeenCalledWith(rows.map((row) => row.id), PROJECT));
  await vi.waitFor(() => expect(screen.queryByText('Tab 0')).toBeNull());
});

it('keeps the tab that home itself opens', async () => {
  const closeMany = await closeAll();

  act(() => arrive(shellDock(SHELLS[1]).toUrl()));

  await vi.waitFor(() => expect(closeMany).toHaveBeenCalledWith([rows[0].id], PROJECT));
});

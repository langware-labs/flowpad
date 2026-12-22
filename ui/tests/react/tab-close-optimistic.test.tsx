/**
 * Optimistic tab close: the chip leaves the strip after the running-session check — before the backend `tab/close` round trip resolves — and a FAILED
 * close resurfaces the chip (CloseFailed) instead of losing the tab.
 *
 * Proven lever (unified-tab-strip.tsx): the strip's working set is
 * `excludeClosingTabs(tabs, useTabLifecycles())`; `closeTabWithLifecycle` sets
 * the `Closing` lifecycle entry synchronously on invocation, so the filter
 * applies without awaiting `Tab.closeById`. Only `Closing` is filtered — a
 * rejection flips the entry to `CloseFailed` and the chip re-renders.
 *
 * Faithful render like tab-close-last-in-project.test.tsx: real
 * <UnifiedTabStrip> + real handleClose over the real all-tabs-store; stubbed
 * boundaries are useDockNavigation and useTerminalStripController.
 */
import { CloseRunningTabsDialog } from '@src/tabs/close-running-tabs';
import { render, fireEvent, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ContextEntitiesEnum, dataContext, dataManager, Project, Tab, tabManager, type TabRow, TypeId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';

const PROJ_A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01';
const SHELL_A = '5e11aaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const SHELL_B = '5e11bbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';

const h = vi.hoisted(() => ({
  openDock: vi.fn(),
  openDockInWindow: vi.fn(),
  closeDock: vi.fn(),
  goHome: vi.fn(),
  currentDock: null as DockPointer | null,
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useCurrentDock: () => h.currentDock,
  useDockNavigation: () => ({
    navigation: {
      openDock: h.openDock,
      openDockInWindow: h.openDockInWindow,
      closeDock: h.closeDock,
      goHome: h.goHome,
    },
    currentDock: h.currentDock,
  }),
}));

vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router')>();
  return { ...actual, useNavigation: () => ({ location: undefined, state: 'idle' }) };
});

vi.mock('@src/tabs/useTerminalStripController', () => ({
  useTerminalStripController: () => ({
    tabsProjectId: PROJ_A,
    newTabMenuItems: [],
    closeShortcutLabel: 'Alt+W',
    trailing: null,
    modals: null,
    isTabCreationPending: false,
    isClaudeCreationPending: false,
    isTerminalCreationPending: false,
    handleStartClaude: vi.fn(),
    handleStartTerminal: vi.fn(),
    handleOpenHistory: vi.fn(),
  }),
}));

import { UnifiedTabStrip } from '@src/pages/flow-page/content-panel/unified-tab-strip';

function shellTab(shellId: string, name: string): TabRow {
  return {
    // A real UUID id — the failure test rehydrates these rows via `new Tab(row)`,
    // which validates the entity id.
    id: shellId.replace('5e11', 'aaaa'),
    pointer: `shell|shell-${shellId}`,
    target_type: 'shell',
    target_id: shellId,
    project_id: PROJ_A,
    name,
    icon_key: 'shell',
    worktree: false,
    tab_order: 0,
    last_active_at: 1000,
    status: 'ready',
    is_disabled: false,
  };
}

async function setupStrip(): Promise<{ tabA: TabRow; tabB: TabRow }> {
  vi.spyOn(Tab, 'previewClose').mockResolvedValue([]);
  const tabA = shellTab(SHELL_A, 'Tab A');
  const tabB = shellTab(SHELL_B, 'Tab B');
  tabManager.adoptGlobal([tabA, tabB]);
  dataManager.updateEntityFromJson<Project>(new Project({ id: PROJ_A, name: 'Project A' }) as never);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, new TypeId(Project.type, PROJ_A));
  h.currentDock = DockPointer.fromTabHash(tabA.pointer);
  return { tabA, tabB };
}

afterEach(async () => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
  resetTabContentLifecycleForTests();
  tabManager.adoptGlobal([]);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, null);
});

describe('optimistic tab close', () => {
  it('asks before leaving a live terminal and cancels without navigation or teardown', async () => {
    const { tabA } = await setupStrip();
    vi.spyOn(Tab, 'previewClose').mockResolvedValue([
      { tab_id: tabA.id, generation: 'current', name: 'Build', working: true },
    ]);
    const close = vi.spyOn(Tab, 'closeById').mockResolvedValue([]);
    const { findByText, getByText } = render(
      <>
        <UnifiedTabStrip />
        <CloseRunningTabsDialog />
      </>,
    );
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true, altKey: true, metaKey: true });
    fireEvent.click(await findByText('Cancel'));
    expect(getByText('Tab A')).toBeTruthy();
    expect(h.openDock).not.toHaveBeenCalled();
    expect(close).not.toHaveBeenCalled();
  });

  it('closes an idle session without asking', async () => {
    const { tabA } = await setupStrip();
    vi.spyOn(Tab, 'previewClose').mockResolvedValue([
      { tab_id: tabA.id, generation: 'current', name: 'Build', working: false },
    ]);
    const close = vi.spyOn(Tab, 'closeById').mockResolvedValue([]);
    vi.spyOn(Tab, 'listAll').mockResolvedValue([]);
    const { queryByTestId } = render(
      <>
        <UnifiedTabStrip />
        <CloseRunningTabsDialog />
      </>,
    );
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true, altKey: true, metaKey: true });
    await waitFor(() => expect(close).toHaveBeenCalledOnce());
    expect(queryByTestId('close-running-tabs')).toBeNull();
  });

  it('keeps the current workspace when a confirmed generation is stale', async () => {
    const { tabA, tabB } = await setupStrip();
    vi.spyOn(Tab, 'previewClose').mockResolvedValue([
      { tab_id: tabA.id, generation: 'old', name: 'Build', working: true },
    ]);
    const close = vi.spyOn(Tab, 'closeById').mockRejectedValue(new Error('stale generation'));
    vi.spyOn(Tab, 'listAll').mockResolvedValue([new Tab(tabA as never), new Tab(tabB as never)]);
    const { findByText, getByText } = render(
      <>
        <UnifiedTabStrip />
        <CloseRunningTabsDialog />
      </>,
    );
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true, altKey: true, metaKey: true });
    fireEvent.click(await findByText('Terminate'));
    await findByText("Couldn't close the tabs");
    fireEvent.click(await findByText('Cancel'));
    expect(close).toHaveBeenCalledWith(tabA.id, { [tabA.id]: 'old' });
    expect(getByText('Tab A')).toBeTruthy();
    expect(h.openDock).not.toHaveBeenCalled();
  });

  it('removes the chip immediately, before the backend close resolves', async () => {
    await setupStrip();

    let finish!: (tabs: Tab[]) => void;
    vi.spyOn(Tab, 'closeById').mockReturnValue(
      new Promise<Tab[]>((resolve) => {
        finish = resolve;
      }),
    );
    vi.spyOn(Tab, 'listAll').mockResolvedValue([]);

    const { queryByText } = render(<UnifiedTabStrip />);
    expect(queryByText('Tab A')).not.toBeNull();

    // Close the active tab via the strip's mod+W shortcut.
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true, altKey: true, metaKey: true });

    await waitFor(() => expect(queryByText('Tab A')).toBeNull());
    finish([]);
    expect(queryByText('Tab B')).not.toBeNull();
  });

  it('resurfaces the chip when the backend close fails', async () => {
    const { tabA, tabB } = await setupStrip();

    const close = vi.spyOn(Tab, 'closeById').mockRejectedValue(new Error('close failed'));
    // Backend truth after the failed close: both tabs still exist.
    vi.spyOn(Tab, 'listAll').mockResolvedValue([new Tab(tabA as never), new Tab(tabB as never)]);

    const { queryByText } = render(<UnifiedTabStrip />);
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true, altKey: true, metaKey: true });
    await waitFor(() => expect(close).toHaveBeenCalledOnce());

    // …but the rejection flips the entry to CloseFailed, which is NOT filtered,
    // so the chip comes back once the store settles.
    await waitFor(() => expect(queryByText('Tab A')).not.toBeNull());
  });
});

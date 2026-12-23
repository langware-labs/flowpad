/**
 * WorkspaceChildStrip — the vibe workspace's own strip over the one-tab model:
 * a fixed non-closable Display header (NOT a tab) + exactly the tabs whose
 * `parent_tab_id` is the PROCESS tab's id. Closing the active child returns to
 * the process dock (the workspace home), never an arbitrary sibling.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Tab, tabKey, tabManager, type ITab } from '@sdk';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React from 'react';

import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { TooltipProvider } from '@src/components/ui/tooltip';

const openDock = vi.fn();
let currentDock: DockPointer | null = null;
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock, navigation: { openDock } }),
  useCurrentDock: () => currentDock,
}));

import { WorkspaceChildStrip } from '@src/pages/flow-page/workspace-child-strip';

const AP = '5e11aaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const PROCESS_TAB_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

function row(id: string, overrides: Partial<ITab> = {}): ITab {
  return {
    id,
    pointer: `{"viewType": "editor", "pointer": "markdown-${id}"}`,
    target_type: 'markdown',
    target_id: `md-${id}`,
    project_id: null,
    name: `child ${id.slice(0, 4)}`,
    icon_key: null,
    worktree: false,
    tab_order: 0,
    last_active_at: null,
    status: null,
    is_disabled: false,
    visible: true,
    parent_tab_id: PROCESS_TAB_ID,
    ...overrides,
  };
}

/** A child row shaped like the workspace's OWN active display (FLOWPAD-2096):
 *  `materializeTab` adopts a `flow show` preview target as a child of the process
 *  tab, but the fixed Display header already represents it — so it gets no chip. */

function processTab(): Tab {
  return new Tab({
    id: PROCESS_TAB_ID,
    pointer: `{"viewType": "shell", "pointer": "agentic_process-${AP}"}`,
    target_type: 'agentic_process',
    target_id: AP,
    visible: true,
    name: 'my agent',
  });
}

const processDock = () => new DockPointer(ViewType.SHELL, `agentic_process-${AP}`);

beforeEach(() => {
  vi.spyOn(Tab, 'listAll').mockImplementation(() => Promise.resolve([...tabManager.getSnapshot()]));
});

afterEach(() => {
  cleanup();
  openDock.mockReset();
  currentDock = null;
  tabManager.adoptGlobal([]);
  vi.restoreAllMocks();
});

describe('WorkspaceChildStrip', () => {
  it('renders only the process tab children; the Display header is not a closable tab', () => {
    const child = row('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
    const foreign = row('cccccccc-cccc-4ccc-8ccc-cccccccccccc', {
      parent_tab_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    });
    const topLevel = row('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', { parent_tab_id: null });
    tabManager.adoptGlobal([processTab(), child, foreign, topLevel]);

    render(
      // The Close-workspace control renders a radix Tooltip, which needs an
      // ambient TooltipProvider — the real app supplies one at its root
      // (App.tsx). Mirror that here.
      <TooltipProvider>
        <WorkspaceChildStrip processTab={processTab()} processDock={processDock()} />
      </TooltipProvider>,
    );

    expect(screen.getByTestId('workspace-display-tab')).toBeTruthy();
    expect(screen.getByText('child bbbb')).toBeTruthy();
    expect(screen.queryByText('child cccc')).toBeNull();
    expect(screen.queryByText('child eeee')).toBeNull();
  });

  it('renders the trailing anchor after the tab strip, at the row end', () => {
    tabManager.adoptGlobal([processTab()]);
    render(
      <TooltipProvider>
        <WorkspaceChildStrip
          processTab={processTab()}
          processDock={processDock()}
          trailing={<div data-testid="anchor-probe" />}
        />
      </TooltipProvider>,
    );
    const row = screen.getByTestId('workspace-display-tab').parentElement!;
    expect(row.lastElementChild?.contains(screen.getByTestId('anchor-probe'))).toBe(true);
  });

  it('renders what the agent showed as an ordinary child chip', () => {
    const child = row('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
    tabManager.adoptGlobal([processTab(), child]);

    render(
      <TooltipProvider>
        <WorkspaceChildStrip processTab={processTab()} processDock={processDock()} />
      </TooltipProvider>,
    );

    expect(screen.getByText('child bbbb')).toBeTruthy();
  });

  it('clicking the Display header navigates to the process dock', () => {
    tabManager.adoptGlobal([processTab()]);
    render(
      // The Close-workspace control renders a radix Tooltip, which needs an
      // ambient TooltipProvider — the real app supplies one at its root
      // (App.tsx). Mirror that here.
      <TooltipProvider>
        <WorkspaceChildStrip processTab={processTab()} processDock={processDock()} />
      </TooltipProvider>,
    );

    fireEvent.click(screen.getByTestId('workspace-display-tab'));
    expect(openDock).toHaveBeenCalledTimes(1);
    expect((openDock.mock.calls[0][0] as DockPointer).pointer).toBe(`agentic_process-${AP}`);
  });

  it('closing the ACTIVE child returns to the process dock', () => {
    const child = row('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
    tabManager.adoptGlobal([processTab(), child]);
    // Make the child the active dock so close must bounce home.
    currentDock = new DockPointer(new Tab(child).dockPointer!);
    vi.spyOn(Tab, 'closeById').mockResolvedValue([]);

    render(
      // The Close-workspace control renders a radix Tooltip, which needs an
      // ambient TooltipProvider — the real app supplies one at its root
      // (App.tsx). Mirror that here.
      <TooltipProvider>
        <WorkspaceChildStrip processTab={processTab()} processDock={processDock()} />
      </TooltipProvider>,
    );
    fireEvent.click(screen.getAllByLabelText('Close tab')[0]);

    expect(openDock).toHaveBeenCalled();
    expect((openDock.mock.calls[0][0] as DockPointer).pointer).toBe(`agentic_process-${AP}`);
  });

  it('a child dropped on the global strip moves into that gap and is opened there', async () => {
    const child = row('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
    const [left, right] = ['11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'].map((id) =>
      row(id, { parent_tab_id: null }),
    );
    const moved = row('33333333-3333-4333-8333-333333333333', { parent_tab_id: null });
    tabManager.adoptGlobal([left, right, processTab(), child, moved]);
    const moveOut = vi.spyOn(Tab, 'moveOutById').mockResolvedValue(moved.id!);
    const key = (r: ITab) => tabKey(new Tab({ ...r }));
    const box = (x: number, y: number, width: number) => () => ({ left: x, top: y, width, height: 35 }) as DOMRect;

    render(
      <TooltipProvider>
        <div data-testid="global" data-tab-drop-target="">
          <span data-testid="left" data-terminal-target={key(left)} />
          <span data-testid="right" data-terminal-target={key(right)} />
        </div>
        <WorkspaceChildStrip processTab={processTab()} processDock={processDock()} />
      </TooltipProvider>,
    );
    screen.getByTestId('global').getBoundingClientRect = box(0, 0, 400);
    screen.getByTestId('left').getBoundingClientRect = box(0, 0, 100);
    screen.getByTestId('right').getBoundingClientRect = box(100, 0, 100);
    // jsdom has no PointerEvent, so fireEvent.pointer* drops clientX.
    const dragTo = (clientX: number, clientY: number) => {
      const at = (type: string, x: number, y: number) =>
        new MouseEvent(type, { clientX: x, clientY: y, bubbles: true });
      fireEvent(screen.getByText('child bbbb'), at('pointerdown', 50, 50));
      fireEvent(window, at('pointermove', clientX, clientY));
      fireEvent(window, at('pointerup', clientX, clientY));
    };

    dragTo(300, 300); // not on the strip
    expect(moveOut).not.toHaveBeenCalled();

    dragTo(90, 10);
    expect(moveOut).toHaveBeenCalledWith(child.id, left.id, right.id);
    await waitFor(() => expect(openDock).toHaveBeenCalledTimes(1));
    expect((openDock.mock.calls[0][0] as DockPointer).pointer).toBe(`markdown-${moved.id}`);
    expect(openDock.mock.calls[0][2]).toEqual({ topLevel: true });
  });
});

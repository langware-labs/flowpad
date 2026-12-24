/**
 * A vibe-only session's Close is its tab's X: it lands on the project's next open
 * tab, and on the project's home only when there is none.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, Tab, tabManager, type TabRow } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';

const PROJECT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01';
const JOBS = '22222222-2222-4222-8222-222222222222';
const OTHER = '33333333-3333-4333-8333-333333333333';

const h = vi.hoisted(() => ({ openDock: vi.fn(), goHome: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: h, currentDock: null }),
}));
vi.mock('@src/hooks/use-launching-agent', () => ({ useVibeOnlyAgent: () => ({ vibe_only: true }) }));

import { SessionAnchor } from '@src/components/terminal/interactive-terminal/SessionAnchor';

function row(id: string, dock: DockPointer, targetId: string, extra: Partial<TabRow> = {}): TabRow {
  return {
    id,
    pointer: dock.toJSON() ?? '',
    target_type: AgenticProcess.type,
    target_id: targetId,
    project_id: PROJECT,
    parent_tab_id: null,
    name: id,
    icon_key: null,
    worktree: false,
    tab_order: 0,
    last_active_at: 1,
    status: null,
    is_disabled: false,
    visible: true,
    ...extra,
  } as TabRow;
}

const jobs = row('jobs', DockPointer.forVibeSession(JOBS), JOBS, { last_active_at: 8 });
// The most recent tab of all, but it lives inside the workspace being closed.
const jobsChild = row('jobs-file', DockPointer.forFile('/tmp/a.md').withHost(`agentic_process-${JOBS}`), 'a', {
  parent_tab_id: 'jobs',
  last_active_at: 9,
});

function closeWith(tabs: TabRow[]) {
  tabManager.adoptGlobal(tabs);
  vi.spyOn(Tab, 'previewClose').mockResolvedValue([]);
  const closeTab = vi.spyOn(Tab, 'closeById').mockResolvedValue([]);
  vi.spyOn(Tab, 'listAll').mockResolvedValue([]);
  render(<SessionAnchor process={new AgenticProcess({ id: JOBS, project_id: PROJECT })} workspace />);
  fireEvent.click(screen.getByTestId('vibe-only-close'));
  return closeTab;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  h.openDock.mockReset();
  h.goHome.mockReset();
  tabManager.adoptGlobal([]);
});

it('a vibe-only session that left Vibe has the switch back into it', () => {
  render(<SessionAnchor process={new AgenticProcess({ id: JOBS, project_id: PROJECT })} />);

  expect(screen.queryByTestId('vibe-only-close')).toBeNull();
  expect(screen.getByTestId('vibe-switch')).toHaveAccessibleName('Enter Vibe mode');
});

describe('closing a vibe-only session', () => {
  it("lands on the project's other open tab, not home", async () => {
    const closeTab = closeWith([row('other', DockPointer.forSession(OTHER), OTHER), jobs, jobsChild]);

    expect(h.goHome).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(h.openDock).toHaveBeenCalledTimes(1));
    expect(h.openDock.mock.calls[0][0].pointer).toBe(DockPointer.forSession(OTHER).pointer);
    await vi.waitFor(() => expect(closeTab.mock.calls.map(([id]) => id)).toEqual(['jobs']));
  });

  it('lands on the project home when it was the last tab', async () => {
    closeWith([jobs, jobsChild]);

    expect(h.openDock).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(h.goHome).toHaveBeenCalledWith({ homePage: true }));
  });
});

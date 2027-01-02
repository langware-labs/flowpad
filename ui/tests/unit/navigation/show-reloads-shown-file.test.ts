/** Re-showing an open file bumps its revision, so its preview reloads — a rewrite on disk fires no FS event. */
import { renderHook } from '@testing-library/react';
import { AgenticProcess, dataManager, fsStore, TypeId } from '@sdk';
import { describe, expect, it, vi } from 'vitest';

type ProcessOp = (typeId: TypeId, op: 'update', data: unknown) => void;
const ops = vi.hoisted(() => ({ latest: null as unknown }));
vi.mock('@sdk/react/hooks', () => ({ useEntityOps: (_types: unknown, cb: unknown) => void (ops.latest = cb) }));
const onProcessUpdate: ProcessOp = (...args) => (ops.latest as ProcessOp)(...args);
vi.mock('@src/navigation/present-dock-tab', () => ({ presentDockTab: vi.fn(() => Promise.resolve()) }));
const screen = vi.hoisted(() => ({
  navigation: { openDock: vi.fn(), replaceDock: vi.fn(), enterVibe: vi.fn() },
  currentDock: null as unknown,
}));
vi.mock('@src/navigation', () => ({ useDockNavigation: () => screen }));
vi.mock('@src/tabs/tab-content-lifecycle', () => ({ makeVibeTab: vi.fn() }));

import { tabManager, type Tab } from '@sdk';
import { useShowTargetListener } from '@src/hooks/use-show-target-listener';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { presentDockTab } from '@src/navigation/present-dock-tab';
import { makeVibeTab } from '@src/tabs/tab-content-lifecycle';

const PATH = '/tmp/report/index.html';
const PROCESS = new TypeId(AgenticProcess.type, '2089496f-5bd1-484c-83d8-6f43f6da0c50');

const revision = () => fsStore.getState().getRevision(LOCAL_COMPUTE_NODE, PATH);
const show = () =>
  dataManager.emit('on_entity_event', PROCESS, 'on_show', {
    kind: 'vfs',
    path: PATH,
    placement: { tab_id: 'tab-1', host: false, project_id: null },
  });

describe('a live show of a file', () => {
  it('bumps the file revision on every show, so an open preview reloads', () => {
    renderHook(() => useShowTargetListener());
    const before = revision();
    show();
    show();
    expect(revision()).toBe(before + 2);
  });
});

/** What the backend stamps on every show. */
const CAUSE = { id: 'c1c1c1c1-0000-4000-8000-000000000000', actor: 'session', trigger: 'show', at: '2026-12-31T00:00:00Z' };

/** `placement.enter`: the session's tab is on Vibe `auto` — its first show makes it a Vibe tab. */
describe('the first show of a session whose tab is on Vibe auto', () => {
  const HOST = PROCESS.toString();
  const enter = (path: string) =>
    dataManager.emit('on_entity_event', PROCESS, 'on_show', {
      kind: 'vfs',
      path,
      placement: { tab_id: 'tab-1', host: false, project_id: null, enter: true, cause: CAUSE },
    });

  it("on screen: one navigation to the item inside the session's Vibe", async () => {
    vi.spyOn(tabManager, 'sessionTab').mockReturnValue({ id: 'tab-1' } as Tab);
    screen.currentDock = DockPointer.forSession(PROCESS.id);
    vi.mocked(presentDockTab).mockClear();
    renderHook(() => useShowTargetListener());
    screen.navigation.openDock.mockClear();
    enter('/tmp/report/a.html');
    expect(screen.navigation.openDock).not.toHaveBeenCalled();
    await Promise.resolve();
    const [dock] = screen.navigation.openDock.mock.calls.at(-1)!;
    expect(dock.hostProcessId).toBe(HOST);
    expect(presentDockTab).not.toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ afterTabId: 'tab-1' }),
    );
  });

  it('in the background: nobody navigates; the tab becomes a Vibe tab and the item its child', async () => {
    screen.currentDock = DockPointer.root();
    screen.navigation.openDock.mockClear();
    const sessionTab = { id: 'tab-1' } as Tab;
    vi.spyOn(tabManager, 'sessionTab').mockReturnValue(sessionTab);
    renderHook(() => useShowTargetListener());
    enter('/tmp/report/b.html');
    await vi.waitFor(() => expect(presentDockTab).toHaveBeenCalled());
    expect(screen.navigation.openDock).not.toHaveBeenCalled();
    expect(makeVibeTab).toHaveBeenCalledWith(sessionTab, expect.objectContaining(CAUSE));
    const [child, slot] = vi.mocked(presentDockTab).mock.calls.at(-1)!;
    expect(child.hostProcessId).toBe(HOST);
    expect(slot).toMatchObject({ parentTabId: 'tab-1' });
  });

  it('another session opens as a tab beside: nobody navigates and the tab does not become Vibe', async () => {
    screen.currentDock = DockPointer.forSession(PROCESS.id);
    screen.navigation.openDock.mockClear();
    vi.mocked(presentDockTab).mockClear();
    vi.mocked(makeVibeTab).mockClear();
    renderHook(() => useShowTargetListener());
    dataManager.emit('on_entity_event', PROCESS, 'on_show', {
      kind: 'dock',
      view_type: 'shell',
      page: 'desk',
      pointer: 'agentic_process-0474f4fa-5dba-4c1a-af02-fa8e872c49ab',
      placement: { tab_id: 'tab-1', host: false, project_id: null, enter: true },
    });
    await vi.waitFor(() => expect(presentDockTab).toHaveBeenCalled());
    expect(vi.mocked(presentDockTab).mock.calls.at(-1)![1]).toMatchObject({ afterTabId: 'tab-1', parentTabId: null });
    expect(screen.navigation.openDock).not.toHaveBeenCalled();
    expect(makeVibeTab).not.toHaveBeenCalled();
  });

  it('a stored show replayed later never enters: the user may have left Vibe since', () => {
    screen.currentDock = DockPointer.forSession(PROCESS.id);
    screen.navigation.openDock.mockClear();
    vi.mocked(presentDockTab).mockClear();
    renderHook(() => useShowTargetListener());
    const stored = { kind: 'vfs', path: '/tmp/report/c.html' };
    const placement = { tab_id: 'tab-1', host: false, project_id: null, enter: true };
    onProcessUpdate(PROCESS, 'update', {
      id: PROCESS.id,
      type: PROCESS.type,
      context_data: {
        last_shown: stored,
        show_placement: placement,
        display_stack: [{ shown_at: new Date(Date.now() + 1000).toISOString() }],
      },
    });
    expect(screen.navigation.openDock).not.toHaveBeenCalled();
    expect(presentDockTab).not.toHaveBeenCalled();
  });
});

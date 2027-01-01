/**
 * useProjectOpener — the surface-derived project-switch decision matrix.
 *
 * "Open a project on home — ANY home, any view mode — stays home on the new
 * project", and on the VIBE home "home" means the hero: the `vibeNoProcess`
 * flag belongs to the branch you reach by LEAVING a workspace, never to this
 * one. Pins the four navigation outcomes of setCurrentProjectContext
 * (reached through ensureProjectAndSetContext) plus the gate/map bypass, so
 * the home-stay invariant can't drift again per call site (the original bug:
 * a resurrected inline copy of this flow lost the home guard and vibe-home
 * switches resumed the target's agentic process).
 */
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// Controllable surface state, read by the mocked navigation/view-mode hooks.
const surface = vi.hoisted(() => ({ isHome: true }));
const openDock = vi.hoisted(() => vi.fn());
const openShellProcess = vi.hoisted(() => vi.fn());
const selectProjectContextMock = vi.hoisted(() => vi.fn(() => Promise.resolve()));
const dockForProjectEntryMock = vi.hoisted(() => vi.fn());

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock: null, navigation: { openDock, openShellProcess } }),
  useIsHomeSurface: () => surface.isHome,
}));
vi.mock('@src/components/project-selector', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  selectProjectContext: selectProjectContextMock,
}));
vi.mock('@src/tabs/project-entry', () => ({
  dockForProjectEntry: dockForProjectEntryMock,
}));
vi.mock('@src/components/agent-layout/agent-layout', () => ({
  useAgentContext: () => ({ computeNode: null }),
}));
const workspaces = vi.hoisted(() => ({ current: [] as unknown[] }));
vi.mock('@src/hooks/use-workspaces', () => ({ useActiveWorkspace: () => ({ workspaces: workspaces.current }) }));
vi.mock('@src/notifications', () => ({ notify: { error: vi.fn(), success: vi.fn() } }));

import { dataContext, lazyAssets, Project, type TypeId } from '@sdk';
import { projectScope } from '@sdk/utils/scope-filter';
import { ViewType } from '@src/types/ViewType';
import {
  useProjectOpener,
  type UseProjectOpenerOptions,
} from '@src/components/open-project-component/use-open-project';

const PROJECT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const PATH = '/proj/switch-target';

const targetProject = {
  id: PROJECT_ID,
  name: PATH,
  fs_storage_mount_path: PATH,
  setupForDesktop: vi.fn(() => Promise.resolve()),
} as unknown as Project;

async function openViaHook(options: UseProjectOpenerOptions = {}) {
  const { result } = renderHook(() => useProjectOpener(options));
  await result.current.ensureProjectAndSetContext(PATH);
}

describe('useProjectOpener — home stays home on the new project', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    surface.isHome = true;
    workspaces.current = [];
    vi.spyOn(lazyAssets, 'refresh').mockResolvedValue([targetProject]);
    // `someone` → localUserTypeId (computed) → getContextEntityTypeId; stub
    // the leaf so the hook sees a logged-in user.
    vi.spyOn(dataContext, 'getContextEntityTypeId').mockReturnValue({ id: 'user' } as unknown as TypeId);
    vi.spyOn(dataContext, 'setActiveEntityTypeId').mockResolvedValue(undefined as never);
    vi.spyOn(dataContext, 'setContextEntityTypeId').mockResolvedValue(undefined as never);
  });

  // Opening a project just opens the project — there is no per-surface branch
  // any more (Vibe used to resume a build process or land on a no-process pane).
  it('home → scope-carrying home dock, loader is the only context writer', async () => {
    await openViaHook();

    expect(openShellProcess).not.toHaveBeenCalled();
    expect(openDock).toHaveBeenCalledTimes(1);
    const dock = openDock.mock.calls[0][0];
    expect(dock.viewType).toBe(ViewType.HOME);
    expect(dock.scopeFilter).toEqual(projectScope(PROJECT_ID));
    expect(dock.options?.vibeNoProcess).toBeUndefined();
    // URL-first: no click-path context writes
    expect(selectProjectContextMock).not.toHaveBeenCalled();
    expect(dockForProjectEntryMock).not.toHaveBeenCalled();
  });

  it("elsewhere → the project's last tab (or landing) via dockForProjectEntry, never a process resume", async () => {
    surface.isHome = false;
    const resumedDock = { viewType: ViewType.SHELL } as never;
    dockForProjectEntryMock.mockResolvedValue(resumedDock);

    await openViaHook();

    expect(dockForProjectEntryMock).toHaveBeenCalledWith(PROJECT_ID, null);
    // A resumed tab is a TOP-LEVEL tab, the same as its chip: never a child of
    // the workspace being left, never painted in its mode.
    expect(openDock).toHaveBeenCalledWith(resumedDock, undefined, { topLevel: true });
    expect(openShellProcess).not.toHaveBeenCalled();
    expect(selectProjectContextMock).not.toHaveBeenCalled();
  });

  it.each([
    ['another workspace', '/proj', 'ws-client'],
    ['the default workspace', '/elsewhere', null],
  ])('opens a project of %s in that workspace', async (_label, root_path, workspace) => {
    workspaces.current = [
      { id: 'ws-default', is_default: true },
      { id: 'ws-client', root_path },
    ];

    await openViaHook();

    expect(openDock).toHaveBeenCalledWith(expect.anything(), undefined, { workspace });
  });

  it('onPicked (gate/map) → context + continuation only, no navigation', async () => {
    const onPicked = vi.fn(() => Promise.resolve());

    await openViaHook({ onPicked });

    expect(selectProjectContextMock).toHaveBeenCalledWith(targetProject);
    expect(onPicked).toHaveBeenCalledWith(targetProject);
    expect(openDock).not.toHaveBeenCalled();
    expect(openShellProcess).not.toHaveBeenCalled();
  });
});

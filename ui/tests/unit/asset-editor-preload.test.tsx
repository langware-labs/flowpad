/**
 * Asset editor cold-open module preloading and navigator splitting:
 *  1. `preloadDockModules` on `/dock/assets/editor/subagent/...` preloads
 *     `AssetsPage`, `AssetEditorRouter`, and `SubAgentAssetEditor` without
 *     preloading `AssetsNavigatorSwitch` or `AssetsBrowsePage`.
 *  2. `preloadDockModules` on browse routes (`/dock/assets/list/...`) preloads
 *     `AssetsNavigatorSwitch` and `AssetsBrowsePage` without editor chunks.
 *  3. `AssetsNavigatorSwitch` renders `AssetsNavigator` on non-agent routes
 *     without pulling in `AgentResourcesNavigator`, and lazily loads
 *     `AgentResourcesNavigator` only for `AssetEditor.AGENT`.
 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AssetEditor } from '@src/navigation/asset-doc-types';

const mocks = vi.hoisted(() => ({
  workspaceImports: 0,
  assetsPageImports: 0,
  editorRouterImports: 0,
  subagentEditorImports: 0,
  navigatorSwitchImports: 0,
  browsePageImports: 0,
  agentResourcesNavigatorImports: 0,
  currentDock: { assetEditor: null as AssetEditor | null },
}));

vi.mock('@src/pages/flow-page/asset-vibe-workspace', () => {
  mocks.workspaceImports += 1;
  return { AssetVibeWorkspace: () => null };
});
vi.mock('@src/components/assets/AssetsPage', () => {
  mocks.assetsPageImports += 1;
  return { AssetsPage: () => null };
});
vi.mock('@src/components/assets/editor/AssetEditorRouter', () => {
  mocks.editorRouterImports += 1;
  return { AssetEditorRouter: () => null };
});
vi.mock('@src/components/assets/editor/subagent/SubAgentAssetEditor', () => {
  mocks.subagentEditorImports += 1;
  return { SubAgentAssetEditor: () => null };
});
vi.mock('@src/components/assets/AssetsBrowsePage', () => {
  mocks.browsePageImports += 1;
  return { AssetsBrowsePage: () => null };
});
vi.mock('@src/components/assets/AssetsNavigator', () => ({
  AssetsNavigator: () => <div data-testid="mock-assets-navigator" />,
}));
vi.mock('@src/components/agent-resources/AgentResourcesNavigator', () => {
  mocks.agentResourcesNavigatorImports += 1;
  return { AgentResourcesNavigator: () => <div data-testid="mock-agent-resources-navigator" /> };
});
vi.mock('@src/components/assets/AssetsNavigatorSwitch', async (importOriginal) => {
  mocks.navigatorSwitchImports += 1;
  return await importOriginal<typeof import('@src/components/assets/AssetsNavigatorSwitch')>();
});
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock: mocks.currentDock }),
}));

const { preloadDockModules } = await import('@src/routes/loaders/preload-dock-modules');

describe('asset editor cold-open preloading', () => {
  beforeEach(() => {
    mocks.currentDock = { assetEditor: null };
  });

  afterEach(() => {
    cleanup();
  });

  it('preloads AssetEditorRouter and SubAgentAssetEditor on subagent editor routes without AssetsNavigatorSwitch', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/assets/editor/subagent/typeid/subagent-123'));

    await vi.waitFor(() => {
      expect(mocks.workspaceImports).toBe(1);
      expect(mocks.assetsPageImports).toBe(1);
      expect(mocks.editorRouterImports).toBe(1);
      expect(mocks.subagentEditorImports).toBe(1);
    });
    expect(mocks.navigatorSwitchImports).toBe(0);
    expect(mocks.browsePageImports).toBe(0);
  });

  it('preloads AssetsNavigatorSwitch and AssetsBrowsePage on browse routes', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/assets/list/subagent'));

    await vi.waitFor(() => {
      expect(mocks.navigatorSwitchImports).toBe(1);
      expect(mocks.browsePageImports).toBe(1);
    });
    expect(mocks.agentResourcesNavigatorImports).toBe(0);
  });

  it('AssetsNavigatorSwitch defers AgentResourcesNavigator until an agent editor route is active', async () => {
    const { AssetsNavigatorSwitch } = await import('@src/components/assets/AssetsNavigatorSwitch');

    mocks.currentDock = { assetEditor: AssetEditor.SUBAGENT };
    render(<AssetsNavigatorSwitch />);
    expect(screen.getByTestId('mock-assets-navigator')).toBeTruthy();
    expect(mocks.agentResourcesNavigatorImports).toBe(0);

    cleanup();
    mocks.currentDock = { assetEditor: AssetEditor.AGENT };
    render(<AssetsNavigatorSwitch />);
    expect(await screen.findByTestId('mock-agent-resources-navigator')).toBeTruthy();
    expect(mocks.agentResourcesNavigatorImports).toBe(1);
  });
});

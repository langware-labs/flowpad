/**
 * Asset browse routes (`/dock/assets/list/...`) preload the whole sidebar, file tree
 * included, and `AssetsBrowsePage`, without the agent-resources tree or editor chunks.
 * `/dock/project/<id>/project-deployments` also preloads `ProjectHome`.
 */
import { describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  editorRouterImports: 0,
  navigatorSwitchImports: 0,
  assetsNavigatorImports: 0,
  browsePageImports: 0,
  projectHomeImports: 0,
  agentResourcesNavigatorImports: 0,
}));

// `_settle-imports.ts` turns the preload off for this tier; this file tests the real one.
vi.unmock('@src/routes/loaders/preload-dock-modules');

vi.mock('@src/pages/flow-page/asset-vibe-workspace', () => ({ AssetVibeWorkspace: () => null }));
vi.mock('@src/components/assets/AssetsPage', () => ({ AssetsPage: () => null }));
vi.mock('@src/components/assets/editor/AssetEditorRouter', () => {
  mocks.editorRouterImports += 1;
  return { AssetEditorRouter: () => null };
});
vi.mock('@src/components/assets/AssetsNavigatorSwitch', () => {
  mocks.navigatorSwitchImports += 1;
  return { AssetsNavigatorSwitch: () => null };
});
vi.mock('@src/components/assets/AssetsNavigator', () => {
  mocks.assetsNavigatorImports += 1;
  return { AssetsNavigator: () => null };
});
vi.mock('@src/components/assets/AssetsBrowsePage', () => {
  mocks.browsePageImports += 1;
  return { AssetsBrowsePage: () => null };
});
vi.mock('@src/components/project-home/ProjectHome', () => {
  mocks.projectHomeImports += 1;
  return { ProjectHome: () => null };
});
vi.mock('@src/components/agent-resources/AgentResourcesNavigator', () => {
  mocks.agentResourcesNavigatorImports += 1;
  return { AgentResourcesNavigator: () => null };
});

const { preloadDockModules } = await import('@src/routes/loaders/preload-dock-modules');

it('preloads the tag browser without importing the WebGL graph', async () => {
  const browser = vi.fn(() => ({ TagBrowserView: () => null }));
  const graph = vi.fn(() => ({ TagGraphView: () => null }));
  vi.doMock('@src/components/tags/TagBrowserView', browser);
  vi.doMock('@src/components/graph-view/TagGraphView', graph);
  preloadDockModules(new URL('https://example.org/dock/tag/browse/ingest.gmail'));
  await vi.dynamicImportSettled();
  expect(browser).toHaveBeenCalledOnce();
  expect(graph).not.toHaveBeenCalled();
  preloadDockModules(new URL('https://example.org/win/tag/graph/ingest.gmail'));
  await vi.dynamicImportSettled();
  expect(graph).toHaveBeenCalledOnce();
});

describe('asset browse route preloading', () => {
  it('preloads AssetsNavigatorSwitch, AssetsNavigator and AssetsBrowsePage without agent-resources or ProjectHome', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/assets/list/subagent'));

    await vi.waitFor(() => {
      expect(mocks.navigatorSwitchImports).toBe(1);
      expect(mocks.assetsNavigatorImports).toBe(1);
      expect(mocks.browsePageImports).toBe(1);
    });
    expect(mocks.agentResourcesNavigatorImports).toBe(0);
    expect(mocks.editorRouterImports).toBe(0);
    expect(mocks.projectHomeImports).toBe(0);
  });

  it('preloads ProjectHome on project-deployments routes', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/project/proj-123/project-deployments'));

    await vi.waitFor(() => {
      expect(mocks.projectHomeImports).toBe(1);
    });
  });
});

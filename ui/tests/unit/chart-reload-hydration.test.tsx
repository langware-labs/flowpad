/**
 * Chart / whiteboard reload hydration:
 *  1. `ChartLoading` holds `PrimaryContentProvider` so deferred chrome queries wait
 *     while the chart view chunk or its source file is loading.
 *  2. `ExcalidrawChartView` starts loading `@excalidraw/excalidraw` concurrently with
 *     `board.json` (`readIfExists`), deduplicates `loadExcalidrawLib()`, and holds
 *     `PrimaryContentProvider` until the canvas mounts.
 *  3. `preloadDockModules` preloads `ChartAssetEditor` on `/dock/assets/editor/chart/...` routes
 *     (Excalidraw itself loads with the chart view, since not every chart is a whiteboard).
 */
import { act, render, screen } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  PrimaryContentProvider,
  PrimaryContentRegion,
  usePrimaryContentReady,
} from '@sdk/react/primary-content';

const mocks = vi.hoisted(() => ({
  excalidrawImports: 0,
  chartEditorImports: 0,
  assetsPageImports: 0,
  workspaceImports: 0,
  mounted: vi.fn(),
}));

// `_settle-imports.ts` turns the preload off for this tier; this file tests the real one.
vi.unmock('@src/routes/loaders/preload-dock-modules');

vi.mock('@excalidraw/excalidraw/index.css', () => ({}));
vi.mock('@excalidraw/excalidraw', () => {
  mocks.excalidrawImports += 1;
  const Excalidraw = ({
    excalidrawAPI,
    initialData,
  }: {
    excalidrawAPI?: (api: unknown) => void;
    initialData?: unknown;
  }) => {
    React.useEffect(() => {
      mocks.mounted(initialData);
      excalidrawAPI?.({
        updateScene: vi.fn(),
        getSceneElements: () => [],
        getAppState: () => ({}),
        getFiles: () => ({}),
      });
    }, [excalidrawAPI, initialData]);
    return <div data-testid="mock-excalidraw-canvas" />;
  };
  const MainMenu = ({ children }: { children?: React.ReactNode }) => <>{children}</>;
  MainMenu.DefaultItems = {
    LoadScene: () => null,
    SaveAsImage: () => null,
    ClearCanvas: () => null,
  };
  return { Excalidraw, MainMenu };
});

vi.mock('@src/pages/flow-page/asset-vibe-workspace', () => {
  mocks.workspaceImports += 1;
  return { default: () => null };
});
vi.mock('@src/components/assets/AssetsPage', () => {
  mocks.assetsPageImports += 1;
  return { default: () => null };
});
vi.mock('@src/components/assets/editor/chart/ChartAssetEditor', () => {
  mocks.chartEditorImports += 1;
  return { default: () => null };
});

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() } }),
}));

const { ChartLoading } = await import('@src/components/assets/editor/chart/chartBase');
const { ExcalidrawChartView, loadExcalidrawLib } = await import(
  '@src/components/assets/editor/chart/ExcalidrawChartView'
);
const { preloadDockModules } = await import('@src/routes/loaders/preload-dock-modules');

function ReadinessProbe() {
  const ready = usePrimaryContentReady();
  return <span data-testid="primary-ready">{String(ready)}</span>;
}

const flushTwoFrames = () =>
  new Promise<void>((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });

afterEach(() => {
  mocks.mounted.mockClear();
});

describe('chart reload hydration', () => {
  it('ChartLoading holds PrimaryContentProvider until unmounted', async () => {
    const { rerender } = render(
      <PrimaryContentProvider navigationKey="chart-loading-test">
        <ReadinessProbe />
        <PrimaryContentRegion>
          <ChartLoading />
        </PrimaryContentRegion>
      </PrimaryContentProvider>,
    );

    await act(async () => {
      await flushTwoFrames();
    });
    expect(screen.getByTestId('primary-ready').textContent).toBe('false');

    rerender(
      <PrimaryContentProvider navigationKey="chart-loading-test">
        <ReadinessProbe />
        <PrimaryContentRegion>
          <div data-testid="chart-ready-body" />
        </PrimaryContentRegion>
      </PrimaryContentProvider>,
    );

    await act(async () => {
      await flushTwoFrames();
    });
    expect(screen.getByTestId('primary-ready').textContent).toBe('true');
  });

  it('ExcalidrawChartView preloads Excalidraw in parallel with board.json and holds readiness until hydrated', async () => {
    let resolveBoard!: (raw: string | null) => void;
    const boardPromise = new Promise<string | null>((resolve) => {
      resolveBoard = resolve;
    });
    const fsRef = {
      path: '/w/p/agentic-assets/chart/demo',
      child: (name: string) => ({
        path: `/w/p/agentic-assets/chart/demo/${name}`,
        readIfExists: () => (name === 'board.json' ? boardPromise : Promise.resolve(null)),
        write: vi.fn(async () => {}),
      }),
      open: vi.fn(),
    } as unknown as import('@sdk').FSRef;
    const chart = {
      name: 'demo',
      format: 'excalidraw',
      typeId: { toString: () => 'chart-11111111-1111-4111-8111-111111111111' },
      markEdit: vi.fn(),
    } as unknown as import('@sdk').Chart;

    render(
      <MemoryRouter>
        <PrimaryContentProvider navigationKey="excalidraw-hydration-test">
          <ReadinessProbe />
          <PrimaryContentRegion>
            <ExcalidrawChartView fsRef={fsRef} chart={chart} />
          </PrimaryContentRegion>
        </PrimaryContentProvider>
      </MemoryRouter>,
    );

    await act(async () => {
      await flushTwoFrames();
    });

    // While board.json is still pending, readiness is held AND @excalidraw/excalidraw
    // was already kicked off in parallel rather than waiting for board.json.
    expect(screen.getByTestId('chart-loading')).toBeTruthy();
    expect(screen.getByTestId('primary-ready').textContent).toBe('false');
    expect(mocks.excalidrawImports).toBe(1);

    // Deduplicated concurrent calls reuse the cached/in-flight lib promise.
    const [a, b] = await Promise.all([loadExcalidrawLib(), loadExcalidrawLib()]);
    expect(a).toBe(b);
    expect(mocks.excalidrawImports).toBe(1);

    const saved = JSON.stringify({
      kind: 'excalidraw',
      version: 1,
      data: { elements: [{ id: 'r1', type: 'rectangle' }], appState: { collaborators: {} }, files: {} },
    });
    await act(async () => {
      resolveBoard(saved);
      await boardPromise;
    });

    expect(await screen.findByTestId('mock-excalidraw-canvas')).toBeTruthy();
    // Ephemeral collaborators Map/object must be stripped on load.
    expect(mocks.mounted).toHaveBeenCalledWith(
      expect.objectContaining({
        elements: [{ id: 'r1', type: 'rectangle' }],
        appState: {},
      }),
    );

    await act(async () => {
      await flushTwoFrames();
    });
    expect(screen.getByTestId('primary-ready').textContent).toBe('true');
  });

  it('preloadDockModules preloads ChartAssetEditor for chart routes', async () => {
    preloadDockModules(new URL('http://localhost:5022/dock/assets/editor/chart/typeid/chart-123'));
    await vi.waitFor(() => {
      expect(mocks.workspaceImports).toBe(1);
      expect(mocks.assetsPageImports).toBe(1);
      expect(mocks.chartEditorImports).toBe(1);
    });
  });
});

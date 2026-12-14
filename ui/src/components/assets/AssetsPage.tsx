import { PrimaryContentFallback } from '@sdk/react/primary-content';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { lazy, Suspense } from 'react';

const AssetEditorRouter = lazy(() =>
  import('@src/components/assets/editor/AssetEditorRouter').then((m) => ({ default: m.AssetEditorRouter })),
);

// Lazy-loaded browsing surface (ProjectHome, AssetListView, ContextFolderBrowser,
// MarkdownIndexPanel -> Milkdown, QuickCreate, column/filter registries): kept off
// the `editor/*` fast path so cold asset editor opens only download the active editor.
const AssetsBrowsePage = lazy(() =>
  import('./AssetsBrowsePage').then((m) => ({ default: m.AssetsBrowsePage })),
);

export function AssetsPage() {
  const { currentDock } = useDockNavigation();
  const isProjectView = currentDock?.viewType === ViewType.PROJECT;
  const effectivePointer = isProjectView
    ? DockPointer.splitProjectPointer(currentDock?.pointer).assetSubPointer
    : (currentDock?.pointer ?? '');

  if (effectivePointer.startsWith('editor/')) {
    return (
      <div className="flex h-full flex-col">
        <div className="flex min-h-0 flex-1">
          <div className="min-w-0 flex-1">
            <Suspense fallback={<PrimaryContentFallback />}>
              <AssetEditorRouter pointer={effectivePointer} />
            </Suspense>
          </div>
        </div>
      </div>
    );
  }

  return (
    <Suspense fallback={<PrimaryContentFallback />}>
      <AssetsBrowsePage />
    </Suspense>
  );
}

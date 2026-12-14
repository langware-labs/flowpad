import { Suspense } from 'react';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { DockPointer } from './DockPointer';
import { NAVIGATOR_REGISTRY } from './navigatorRegistry';
import { PageId } from '@sdk';

/**
 * NavigatorSlot — Zone B. Reads the active view from the URL (currentDock) and
 * renders that view's registered navigator, or nothing (body goes full-width).
 * The component-per-view registry keeps hooks unconditional: switching views
 * unmounts the old navigator and mounts the new one.
 */
export function NavigatorSlot() {
  const { currentDock, isDockUrl } = useDockNavigation();
  const afterPrimary = useAfterPrimaryContent();
  const viewType = isDockUrl && currentDock?.viewType ? currentDock.viewType : ViewType.HOME;
  // Hub Wiki assets use entity record/fs, not the Desk's local asset inventory.
  if (currentDock?.page === PageId.HUB) return null;
  // A collaboration room owns its own left panel (Shared Sessions) — it is not
  // an asset browser, so suppress the project AssetsNavigator when a room is
  // active in the URL.
  if (viewType === ViewType.PROJECT && DockPointer.parseProjectPointer(currentDock?.pointer).roomId) {
    return null;
  }
  // On cold asset editor opens, wait until primary content has painted before
  // mounting the lazy AssetsNavigatorSwitch (~50+ sidebar modules + inventory
  // queries) so it cannot starve the editor's record/refs and editor chunks.
  // `useAfterPrimaryContent` latches true once primary content paints, so later
  // editor tab switches keep the navigator mounted without flicker.
  if ((viewType === ViewType.ASSETS || viewType === ViewType.PROJECT) && currentDock?.assetEditor && !afterPrimary) {
    return null;
  }
  const Navigator = NAVIGATOR_REGISTRY[viewType];
  return Navigator ? (
    <Suspense fallback={null}>
      <Navigator />
    </Suspense>
  ) : null;
}

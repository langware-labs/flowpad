import { useLingui } from '@lingui/react/macro';
import type { TypeId } from '@sdk';
import { EntityActionsToolbar } from '@src/components/entity-actions/EntityActionsToolbar';
import { favoriteTargetForDock } from '@src/components/favorites/favorite-target';
import { chromeActionClusterClassName } from '@src/components/entity-actions/action-button-styles';
import { BookmarksStarButton } from './BookmarksStarButton';
import { PageShareButton } from './PageShareButton';
import { RecordingIndicator } from './RecordScreenButton';
import { TopBarMoreMenu } from './TopBarMoreMenu';
import type { DockPointer } from '@src/navigation/DockPointer';

/**
 * Bookmark / share / pop-out for whatever the bar is currently addressing, then the menu.
 *
 * Every one of these is an existing surface — this only picks the target and
 * mounts them. In particular the cluster is the SAME `EntityActionsToolbar` the
 * asset editor header uses, in the same order, so the actions don't drift into
 * two dialects of themselves. The menu (`TopBarMoreMenu`: Record screen, Context,
 * Remote control) is last, after the star; a running recording
 * shows its stop button before the cluster.
 *
 * Chat about a document is NOT here: it is per viewer (`ViewerChatToggle`).
 */
export function TopBarActions({
  targetTypeId,
  targetTitle,
  dock,
}: {
  targetTypeId: TypeId | null;
  targetTitle: string;
  dock: DockPointer | null;
}) {
  const { t } = useLingui();

  // The star is rendered HERE, never by the toolbar
  // (`hideFavorite`). It has to be wrapped to carry the bookmarks menu, and the
  // toolbar's copy would be a second star sitting beside it.
  const favorite = favoriteTargetForDock(
    dock,
    targetTypeId ? { typeId: targetTypeId, entity: null } : null,
    targetTitle || t`Bookmarked view`,
  );

  if (!targetTypeId && !dock) return null;
  // A transcript opened by file has no entity target, but the page still shows one session.
  const transcript = dock?.transcriptSessionTypeId ?? null;
  return (
    <>
      <RecordingIndicator />
      <div
        className={`flex shrink-0 items-center gap-0.5 ${chromeActionClusterClassName}`}
        data-testid="top-nav-actions"
      >
        {targetTypeId ? (
          <EntityActionsToolbar
            // The bar outlives the page: a dialog opened for one target closes with it.
            key={targetTypeId.toString()}
            typeId={targetTypeId}
            favoriteTitle={targetTitle}
            variant="compact"
            // The chrome size is applied from the bar, not inside the toolbar —
            // the toolbar's compact size belongs to the entity headers that share
            // it.
            className={`shrink-0 ${chromeActionClusterClassName}`}
            // The bar owns the star (it carries the bookmarks menu), so the toolbar
            // must not draw a second one.
            hideFavorite
          />
        ) : (
          dock && <PageShareButton key={dock.vfsPath?.machinePath} dock={dock} />
        )}
        {favorite && <BookmarksStarButton favorite={favorite} />}
        <TopBarMoreMenu contextTypeId={targetTypeId ?? transcript} contextTitle={targetTitle} />
      </div>
    </>
  );
}

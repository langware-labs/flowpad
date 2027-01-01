import { FavoriteStar } from '@src/components/favorites/FavoriteStar';
import { useFavorites, type FavoriteRef } from '@src/hooks/use-favorites';
import { animatePointToBookmarks } from '@src/lib/minimize-to-element';

/**
 * A tab's own bookmark toggle, in the header of the tab's card — the navigation
 * bar's star for THIS tab, whichever tab is active. Same `FavoriteRef`, so the
 * two stars light together.
 *
 * Turning it ON flies a copy of the chip into the bar's bookmarks star:
 * nothing moved, the flight just says "that is where it is saved".
 */
export function TabFavoriteStar({ favorite, chip }: { favorite: FavoriteRef; chip: () => HTMLElement | null }) {
  const { isFavorited } = useFavorites();
  const on = !!isFavorited(favorite.entityType, favorite.entityId);
  return (
    // A press in the card still bubbles to the chip, which drags on pointer-down.
    <span
      className="inline-flex shrink-0"
      onPointerDown={(e) => e.stopPropagation()}
      data-testid="tab-favorite-star"
      data-favorited={on ? 'true' : undefined}
    >
      <FavoriteStar
        {...favorite}
        hoverSurface="none"
        size={12}
        // The hover of the card actions beside it.
        className="p-0.5 hover:bg-muted-foreground/20"
        onFavorited={() => animatePointToBookmarks(chip())}
      />
    </span>
  );
}

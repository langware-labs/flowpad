import { DockPointer } from './DockPointer';
import { ROOT_PATH } from './url-builder';

/** The dock a URL addresses, or null for a page that is not one; an invalid dock URL reads as the default dock. */
export function dockFromUrl(isDockPath: boolean, pathname: string, url: string): DockPointer | null {
  if (isDockPath) {
    try {
      return DockPointer.fromUrl(url);
    } catch (error) {
      console.warn('[dockFromUrl] Invalid URL, returning default dock:', error);
      return new DockPointer();
    }
  }
  // The app root is an ordinary location, not the absence of one — so `/` and
  // its options (`?journeyId=`, `?highlight=`, `?scope-…`) are readable
  // through the pointer like anywhere else. This is what lets the param hooks
  // stop reaching for `useSearchParams` behind the pointer's back.
  if (pathname === ROOT_PATH) return DockPointer.root().withOptionsFromUrl(url);
  // Another top-level route (discover, an invite landing): genuinely not a
  // dock, and not the home either. Still null.
  return null;
}

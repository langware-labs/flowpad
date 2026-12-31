/**
 * Load-time redirect resolvers — the generic seam for "redirect into X on
 * page load" features (journeys' auto-launch is the first). The loader stays
 * feature-agnostic: features register a resolver from their own module; the
 * home loader just runs the list before render.
 *
 * A resolver returns a `redirect(...)` Response to take over the load, or
 * null to pass. Resolvers must never throw the load away — fail to null.
 */
import { PageId } from '@sdk';
import { isDeepLinkAction } from '@src/navigation/inbound-link';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { REDIRECT_REASON_HEADER } from './redirect-history';

export type LoadRedirectResolver = (request: Request) => Promise<Response | null>;

/**
 * The project an AMBIENT redirect may act on for this load, or `undefined`
 * when no ambient redirect is allowed here at all. Shared by every resolver so
 * "which desktop project is this load about" is decided once:
 *
 *  - `?action=open` / `?action=launch` (`DeepLinkAction`) is a deep link the user was SENT here by; it outranks an
 *    ambient redirect, which would rewrite the query before anything read it
 *    (a launched sandbox once came up with no project that way).
 *  - Hub Project routes reuse the pointer grammar, but the Hub runs nothing.
 *  - A shell route is already inside a session.
 *  - A project route naming something inside the project (`<id>/editor/…`,
 *    a room, a conversation) was asked for; only the bare project landing is.
 *
 * `null` means "allowed, but no project in the URL" — `/` and non-dock routes,
 * where the caller decides on a fallback (the adopted default project, or an
 * unscoped query).
 */
export function ambientLoadProjectId(request: Request): string | null | undefined {
  const url = new URL(request.url);
  if (isDeepLinkAction(url.searchParams.get('action'))) return undefined;
  try {
    const dock = DockPointer.fromUrl(url.toString());
    if (dock.page === PageId.HUB || DockPointer.isSessionView(dock.viewType)) return undefined;
    if (dock.viewType === ViewType.PROJECT) {
      // Only the project LANDING is ambient. A URL naming something inside the
      // project (an asset, a room, a conversation) is where the user asked to
      // go — a terminal link to a report must open the report, not an agent.
      if (projectSubPath(dock.pointer)) return undefined;
      return DockPointer.parseProjectPointer(dock.pointer).projectTypeId?.id ?? null;
    }
  } catch {
    // Not a dock URL: fall through to the caller's fallback.
  }
  return null;
}

/** Whatever a project pointer names after its project segment ('' for the landing). */
function projectSubPath(pointer: string | null | undefined): string {
  return (pointer ?? '').split('/').filter(Boolean).slice(1).join('/');
}

const resolvers = new Map<LoadRedirectResolver, string>();

/** `name` is what the navigation's `redirect` line says sent it on. */
export function registerLoadRedirect(name: string, fn: LoadRedirectResolver): void {
  resolvers.set(fn, name);
}

/** First redirect wins; null when no feature wants this load. */
export async function runLoadRedirects(request: Request): Promise<Response | null> {
  for (const [fn, name] of resolvers) {
    try {
      const r = await fn(request);
      if (!r) continue;
      r.headers.set(REDIRECT_REASON_HEADER, name);
      return r;
    } catch (e) {
      console.debug('[load-redirects] resolver skipped', e);
    }
  }
  return null;
}

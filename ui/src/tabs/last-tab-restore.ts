import { Layout } from '@sdk';
import { redirect } from 'react-router';

import { DockPointer } from '@src/navigation/DockPointer';
import { isFramed } from '@src/tabs/embedded-tab';

/**
 * Restore the last view on launch, the way an IDE reopens where you left off — and with no last
 * place (a first launch, or the user left from Home), open the Stream Inbox: it is the first and default screen.
 *
 * The app launches at a BARE `/` — Electron loads the backend root, a browser
 * opens the address — while every in-app navigation to Home states its mode
 * (`?viewMode=…`). So a document that opened at a bare `/` was launched, and
 * only its first home load restores; a reload stays where it is, and Home
 * stays Home.
 *
 * What is restored is the last PLACE: every dock load in the main window
 * records its URL (canonical — scope and view mode included, so the restore
 * lands in one hop), and Home, the view with no tab, forgets it. A user who left
 * a tab for Home comes back to Home. Closing the shown tab moves the window
 * elsewhere, which records that place instead.
 *
 * Per instance by construction: each instance serves its UI from its own port,
 * so `localStorage` is a separate origin for each.
 */
const STORAGE_KEY = 'flowpad.lastDockUrl';

/** Decided once, from the document's own URL and how it was reached; ended after the launch's one
 *  resolver pass. */
let launchPending = isLaunch(window.location, documentNavigationType());

/**
 * A document opened at a bare `/` is a launch — unless the browser reached it through history or a
 * reload. The home loader canonicalizes `/?viewMode=…` to the bare `/` now, so Home's own URL and
 * history entries are bare too: Back onto Home or reloading Home must keep the user on Home rather
 * than re-running launch restore (which would bounce to the Stream Inbox or the last dock).
 */
function isLaunch(url: Pick<URL, 'pathname' | 'search'>, navigationType: string | null): boolean {
  // A framed Flowpad (a web page tab showing a Flowpad address) is no launch: the last place is the tab
  // that frames it, so restoring it would frame Flowpad again, without end.
  return !isFramed() && isBareRoot(url) && navigationType !== 'back_forward' && navigationType !== 'reload';
}

/** How this document was reached (`navigate` | `reload` | `back_forward` | `prerender`), when known. */
function documentNavigationType(): string | null {
  try {
    const [entry] = performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];
    return entry?.type ?? null;
  } catch {
    return null;
  }
}

function isBareRoot(url: Pick<URL, 'pathname' | 'search'>): boolean {
  return url.pathname === '/' && url.search === '';
}

/** Storage can be unavailable (private mode, blocked site data): the launch then opens Home, as before. */
function storage<T>(fn: (s: Storage) => T): T | null {
  try {
    return fn(localStorage);
  } catch {
    return null;
  }
}

/**
 * A clean start — what the desktop shell loads after it recovered a hung or crashed window
 * (`electron/renderer-watchdog.js`): Home, with no last-place restore and no launch redirect, so the
 * page that hung cannot reopen itself.
 */
const SAFE_START_PARAM = 'safeStart';

export function isSafeStart(url: URL): boolean {
  return url.pathname === '/' && url.searchParams.has(SAFE_START_PARAM);
}

/** The main window finished loading `dock` at `url`. Pop-out windows (`/win`) never speak for it. */
export function rememberLastPlace(dock: DockPointer, url: string): void {
  if (dock.layout === Layout.DOCK && !isFramed()) storage((s) => s.setItem(STORAGE_KEY, url));
}

/** The main window landed on Home — the view with no tab. */
export function forgetLastPlace(): void {
  if (!isFramed()) storage((s) => s.removeItem(STORAGE_KEY));
}

/** The launch's one resolver pass is over, whichever redirect (if any) took it. */
export function endLaunch(): void {
  launchPending = false;
}

/**
 * On a launch, the last place, else the Stream Inbox; null (stay on Home) for any other home load. It takes
 * the bare launch URL's place (I7), so that URL is not left behind as a Back step.
 */
export function lastPlaceRestoreRedirect(request: Request): Promise<Response | null> {
  if (!launchPending || new URL(request.url).pathname !== '/') return Promise.resolve(null);
  const url = storage((s) => s.getItem(STORAGE_KEY)) ?? DockPointer.forStreamInbox().toUrl('/');
  return Promise.resolve(redirect(url));
}

export function resetLastPlaceRestoreForTests(documentUrl: string, navigationType: string | null = 'navigate'): void {
  launchPending = isLaunch(new URL(documentUrl), navigationType);
}

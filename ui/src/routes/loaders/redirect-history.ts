import { arriveAt, isInHistory, redirectedTo, type Navigation } from '@src/navigation/tab-switch-state';
import { redirect, type DataStrategyFunction, type DataStrategyResult } from 'react-router';

/** Which rule redirected, for the `redirect` line. Without one it is the address itself that was rewritten. */
export const REDIRECT_REASON_HEADER = 'X-Flow-Redirect';

/** `redirect(url)` that says why the page goes somewhere else than asked. */
export function redirectBecause(reason: string, url: string): Response {
  return redirect(url, { headers: { [REDIRECT_REASON_HEADER]: reason } });
}

/**
 * I7 (docs/navigation/dock-loading.md): a loader redirect takes the place of the
 * URL being loaded, and only that URL. Decided here, once per load, for every
 * loader — loaders just `redirect()`.
 *
 * React Router writes history only after the loaders finish, and it fixes a
 * redirect's push/replace from the redirect alone (`X-Remix-Replace`), never
 * from the navigation that caused it. So:
 *
 * - The address bar already shows the URL being loaded (cold load, reload,
 *   Back/Forward): the redirect REPLACES it, or it would stay behind as a Back
 *   step that bounces forward.
 * - It does not (an in-app navigation): the redirect must not replace, or it
 *   overwrites the page the user came from. The navigation then writes the
 *   target itself — a push, or a replace if it was one.
 */
export const redirectHistoryStrategy: DataStrategyFunction = async ({ request, matches }) => {
  const nav = arriveAt(request.url);
  const toLoad = matches.filter((m) => m.shouldLoad);
  const results = await Promise.all(toLoad.map((m) => m.resolve()));
  const committed = isInHistory(request.url);
  const keyed: Record<string, DataStrategyResult> = {};
  toLoad.forEach((m, i) => {
    keyed[m.route.id] = settleRedirect(results[i], committed, request.signal.aborted ? null : nav);
  });
  return keyed;
};

/** `nav` is null when a newer navigation took over: this redirect goes nowhere. */
function settleRedirect(result: DataStrategyResult, replace: boolean, nav: Navigation | null): DataStrategyResult {
  const response = result.result;
  if (response instanceof Response && response.status >= 300 && response.status < 400) {
    if (replace) response.headers.set('X-Remix-Replace', 'true');
    else response.headers.delete('X-Remix-Replace');
    const to = response.headers.get('Location');
    if (nav && to) redirectedTo(nav, to, response.headers.get(REDIRECT_REASON_HEADER) ?? 'address');
  }
  return result;
}

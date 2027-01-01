/**
 * The state key a window or page presents to the local server, which answers no API call without one it minted
 * (`flow_sdk/core/webapp/page_key.py`).
 *
 * The key arrives as `globalThis.__FLOWPAD_STATE_KEY__` (the server writes it into the page, the host into
 * an MCP page) or, for a page with no injection (a dev-server app), as `?state=` in its own URL. The
 * app's own shell also keeps it in `sessionStorage` so its own script reload still has it — and ONLY the
 * top-level window does: a frame sharing that storage must not borrow the app's key.
 *
 * A refusal names its reason in `X-Flowpad-Gate: state=missing|unknown` (`stateRefusal`). What the page then says is
 * `page-notice.ts`; asking for a key is `page-access.ts`.
 */

const STORE = 'flowpad.stateKey';
export const STATE_HEADER = 'X-Flowpad-State';
/** The query a page's address carries its key in (the server reads the same name: `page_key.QUERY`). */
export const STATE_QUERY = 'state';
/**
 * The same key under the name the app's own navigation carries it (the dock option `stateKey`, `STATE_KEY_PARAM` in
 * `ui/src/navigation/DockPointer.ts`). A framed shell that moved inside itself has only this one: a frame never reads
 * the stored copy, so without it every call after the first move answers 403.
 */
const DOCK_STATE_QUERY = 'stateKey';
const HAS_STATE_QUERY = new RegExp(`[?&]${STATE_QUERY}=`);

/** Why a key was refused. */
export type Refusal = 'missing' | 'unknown';

function isTopLevel(): boolean {
  try {
    return window.top === window;
  } catch {
    return false;
  }
}

function recall(): string | null {
  try {
    return window.sessionStorage.getItem(STORE);
  } catch {
    return null;
  }
}

/** Keep the key for this window alone: a frame shares the storage and must not borrow it. */
function remember(key: string): void {
  if (!isTopLevel()) return;
  try {
    window.sessionStorage.setItem(STORE, key);
  } catch {
    /* storage can be blocked: the key still works until the document reloads */
  }
}

/** The key this window or page presents, or null when it holds none. */
export function stateKey(): string | null {
  const injected = (globalThis as { __FLOWPAD_STATE_KEY__?: unknown }).__FLOWPAD_STATE_KEY__;
  if (typeof injected === 'string' && injected) {
    remember(injected);
    return injected;
  }
  const query = new URLSearchParams(globalThis.location?.search ?? '');
  const fromUrl = query.get(STATE_QUERY) || query.get(DOCK_STATE_QUERY);
  if (fromUrl) return fromUrl;
  return isTopLevel() ? recall() : null;
}

/**
 * `url` carrying a key as its `state` query — what lets a request that cannot send a header (a module `import()`,
 * a frame's address) present it. Defaults to this window's own key; a key already in the url stays; no key leaves
 * the url as it was. The fragment, if any, stays last.
 */
export function withStateKey(url: string, key: string | null | undefined = stateKey()): string {
  if (!url || !key) return url;
  const [beforeHash, ...hash] = url.split('#');
  if (HAS_STATE_QUERY.test(beforeHash)) return url;
  const joined = `${beforeHash}${beforeHash.includes('?') ? '&' : '?'}${STATE_QUERY}=${encodeURIComponent(key)}`;
  return hash.length ? `${joined}#${hash.join('#')}` : joined;
}

/** Open this page again with the key it was just given. */
export function reopenWith(key: string): void {
  remember(key);
  location.replace(addressWithKey(location, key));
}

/**
 * A page's address, as it is, with `key` in place of the one it carried: `withStateKey` keeps that one. The origin is
 * spelled out, because a path of `//host` alone leaves the site.
 */
export function addressWithKey(page: Pick<Location, 'origin' | 'pathname' | 'search' | 'hash'>, key: string): string {
  const kept = page.search
    .slice(1)
    .split('&')
    .filter((part) => part && ![STATE_QUERY, DOCK_STATE_QUERY].includes(part.split('=')[0]));
  const query = [...kept, `${STATE_QUERY}=${encodeURIComponent(key)}`].join('&');
  return `${page.origin}${page.pathname}?${query}${page.hash}`;
}

/** The reason a response says the key was refused, or null when it is some other answer. */
export function stateRefusal(headers: unknown): Refusal | null {
  const gate = String((headers as Record<string, unknown> | undefined)?.['x-flowpad-gate'] ?? '');
  const found = /(?:^|;\s*)state=(missing|unknown)\b/.exec(gate);
  return found ? (found[1] as Refusal) : null;
}

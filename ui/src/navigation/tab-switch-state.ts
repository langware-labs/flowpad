/**
 * The navigation in flight: its cause (`NavigationCause`), and when it started.
 *
 * It begins in `openDock` / a detached commit / a real popstate — or with the page load itself — and every
 * later log point (loader, commit, paint, ready, error) stamps its line with `nav=<id>` and the ms since
 * that start, so one navigation reads as one group of lines. The tab it opens records the same cause.
 */
import { causeLabel, causeNow, causeOfNavigation, toplog, type CauseHint, type NavigationCause } from '@sdk';
import { getHistoryPosition, readIdx } from '@src/navigation/history-position-store';
import { inboundParams, isDeepLinkAction } from '@src/navigation/inbound-link';
import { v4 as uuidv4 } from 'uuid';

type DockLike = { viewType?: string | null; pointer?: string | null } | null;

export interface Navigation {
  cause: NavigationCause;
  t0: number;
  /** It already wrote its `ready` line (one per navigation). */
  readyLogged: boolean;
  /** Where our own code last sent the router: a load of any other address was asked for by nobody we know. */
  target: string;
}

const TAGS = ['navigation', 'tab_switch'];
let current: Navigation | null = null;

function pathOf(url: string): string {
  const { pathname, search } = new URL(url, window.location.origin);
  return pathname + search;
}

/** True when the address bar shows `url` (path + search; a request never carries a hash). */
export function isInHistory(url: string): boolean {
  return pathOf(url) === pathOf(window.location.href);
}

/** The page load is a navigation too: what the address bar was asked for. */
function pageLoad(): Navigation {
  const entry = performance.getEntriesByType?.('navigation')[0] as PerformanceNavigationTiming | undefined;
  const source = isDeepLinkAction(inboundParams().get('action')) ? 'deep_link' : (entry?.type ?? 'navigate');
  const at = new Date(performance.timeOrigin).toISOString();
  return {
    cause: causeNow({ id: uuidv4(), actor: 'user', trigger: 'url', source, at }), // an id of its own: no click asked for it
    t0: 0,
    readyLogged: false,
    target: pathOf(window.location.href),
  };
}

/** The navigation in flight. Work that can outlive it (a loader) takes this once, at its start. */
export function currentNavigation(): Navigation {
  return (current ??= pageLoad());
}

/** `viewType:pointer` — the one spelling of a dock in the `navigation` and `tab_switch` trails. */
export function dockLabel(d: DockLike): string | null {
  return d ? `${d.viewType}:${d.pointer ?? ''}` : null;
}

/** The one `start` line of a navigation. Unexplained, it also says which code asked. */
function logStart(from: string, to: string): void {
  if (!toplog.isOn(TAGS)) return;
  const { cause } = currentNavigation();
  const stack = cause.actor === 'unknown' ? (new Error().stack ?? '').split('\n').slice(3, 10) : [];
  const caller = stack.length ? ` caller=${stack.map((l) => l.trim()).join(' < ')}` : '';
  toplog.log(TAGS, `start ${causeLabel(cause)} from=${from} to=${to} visibility=${document.visibilityState}${caller}`);
}

/** A navigation that will actually move the app: give it its cause, and say so. */
export function beginTabSwitch(hint: CauseHint | undefined, url: string, from?: DockLike, to?: DockLike): void {
  const left = currentNavigation().target;
  current = { cause: causeOfNavigation(hint), t0: performance.now(), readyLogged: false, target: pathOf(url) };
  logStart(dockLabel(from ?? null) ?? left, dockLabel(to ?? null) ?? current.target);
}

/**
 * A real history step (browser, Electron gesture, mouse buttons) is a navigation. Call it BEFORE the router is
 * made: listeners on `window` run in the order they were added, and the router's own starts the loader.
 */
export function followHistorySteps(): void {
  window.addEventListener('popstate', (e) => {
    if (!e.isTrusted) return; // our own (`commitDetached`), which began its navigation already
    const idx = readIdx(window);
    const from = getHistoryPosition().idx;
    const trigger = idx === null || from < 0 ? 'history' : idx > from ? 'forward' : 'back';
    beginTabSwitch({ actor: 'user', trigger, source: '' }, window.location.href); // not about the last click
  });
}

/** The page load began before the log could be asked whether it is on. */
export function logPageLoad(): void {
  logStart('-', currentNavigation().target);
}

/** The router starts loading `url`. One that is neither on screen nor where we sent it came around our code. */
export function arriveAt(url: string): Navigation {
  if (pathOf(url) !== currentNavigation().target && !isInHistory(url)) {
    beginTabSwitch({ actor: 'unknown', trigger: 'router' }, url);
  }
  return currentNavigation();
}

/** A loader sent `nav` on to `to`. */
export function redirectedTo(nav: Navigation, to: string, reason: string): void {
  nav.target = pathOf(to);
  toplog.log(TAGS, `redirect ${sinceTabSwitch(nav)} reason=${reason} to=${nav.target}`);
}

/** `nav=<id> +<ms>ms` — the prefix every line of a navigation after its `start` carries. */
export function sinceTabSwitch(nav: Navigation = currentNavigation()): string {
  return `nav=${nav.cause.id.slice(0, 8)} +${Math.round(performance.now() - nav.t0)}ms`;
}

/** A click that moves nothing says so. */
export function logNoop(reason: string, dock: DockLike): void {
  toplog.log(TAGS, `noop ${sinceTabSwitch()} reason=${reason} to=${dockLabel(dock)}`);
}

/** First caller per navigation wins the `ready` line; every later one gets false. */
export function claimTabSwitchReady(): boolean {
  const nav = currentNavigation();
  if (nav.readyLogged) return false;
  nav.readyLogged = true;
  return true;
}

export function resetNavigationForTests(): void {
  current = null;
}

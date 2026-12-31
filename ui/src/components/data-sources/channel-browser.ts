/**
 * The browser a channel reads through, as its row shows it — live, from this computer's browser list
 * (the footer menu's `browser-status`), so a browser that is gone, not set up or not running warns on the
 * row BEFORE a read fails; and after a read failed, from the source's own error code.
 *
 * `config.browser` holds `default` (the browser selected on this computer) or a browser's id. An empty
 * value is the default; an old driver name (`chrome_debug`) is that driver's one browser when there is
 * exactly one — the backend reads it the same way.
 */
import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import type { BrowserStatus, BrowserTab, DataSource, IBrowser } from '@sdk';
import { ownWords } from './source-attention';
import { choiceOf } from './source-form';

export const DEFAULT_BROWSER = 'default';

export type BrowserProblem =
  | 'not_selected'
  | 'not_found'
  | 'setup_required'
  | 'not_connected'
  | 'worker_cannot_use'
  | 'signed_out'
  | 'shared'
  | 'account_changed';

/** What a person can do from the line. */
export type BrowserVerb = 'open' | 'pick' | 'setup' | 'sign_in';

export interface BrowserLine {
  /** The browser the channel reads through now; "" when none can be named. */
  browser: string;
  name: string;
  /** It follows the browser selected on this computer. */
  isDefault: boolean;
  problem: BrowserProblem | null;
  verb: BrowserVerb;
  /** The line: "Chrome debug · default", "Chrome debug not connected · Open". */
  text: string;
  /** The hover: the whole reason. */
  title: string;
  /** The problem in a few words ("Not signed in"); "" when there is none. */
  status: string;
}

const VERB: Record<BrowserProblem, BrowserVerb> = {
  not_selected: 'pick',
  not_found: 'pick',
  setup_required: 'setup',
  not_connected: 'open',
  worker_cannot_use: 'pick',
  signed_out: 'sign_in',
  shared: 'pick',
  account_changed: 'pick',
};

/** The source's error code, as a browser problem; null for any other error: a plain `not_found` is a missing page or
 *  feed, never a missing browser. */
const fromError = (code: string | null | undefined): BrowserProblem | null => {
  const problem = code === 'account_changed' ? code : /^browser_(.+)$/.exec(code || '')?.[1] ?? '';
  return problem in VERB ? (problem as BrowserProblem) : null;
};

/** The browser id a stored value names, as the backend reads it (`parse_browser_id`): `<app>:<profile>`, or the
 *  old kind form `chrome.extension.name.Profile 1`; "" for anything else (a driver's name, say). */
const OLD_KIND = '.name.';
export function browserIdOf(value: string): string {
  const old = value.indexOf(OLD_KIND);
  if (old >= 0) {
    const head = value.slice(0, old);
    const app = head.slice(0, head.lastIndexOf('.'));
    const profile = value.slice(old + OLD_KIND.length);
    return head.includes('.') && app && profile ? `${app}:${profile}` : '';
  }
  const sep = value.indexOf(':');
  return sep > 0 && sep < value.length - 1 ? value : '';
}

/** An error the browser line itself shows, with its own fix. */
export const isBrowserError = (code: string | null | undefined): boolean => fromError(code) !== null;

/** The browser a channel is pinned to, by id; "" when it follows the default. */
export function pinnedBrowser(source: DataSource, browsers: IBrowser[]): string {
  const value = choiceOf((source.config ?? {}).browser)?.id ?? '';
  if (!value || value === DEFAULT_BROWSER) return '';
  const id = browserIdOf(value);
  if (id) return id;
  const same = browsers.filter((b) => b.driver === value && b.pickable);
  return same.length === 1 ? same[0].id : '';
}

/** The browsers a channel can be pinned to: the ones that can be used now. A browser that is not set up,
 *  or that the person hid, is not offered. */
export const browserChoices = (status: BrowserStatus | null): IBrowser[] =>
  (status?.browsers ?? []).filter((b) => b.pickable && !b.hidden);

/** The line's dot: green connected, grey not running, amber anything to fix. */
export type BrowserDot = 'connected' | 'off' | 'warn';
export const DOT_CLASS: Record<BrowserDot, string> = {
  connected: 'bg-emerald-500',
  off: 'bg-muted-foreground',
  warn: 'bg-amber-500',
};

/** The line's one button: a working browser shows the channel's tab; a problem gets its own fix. */
export type BrowserAction = 'show' | BrowserVerb;

/** What the line under a channel shows: a dot, a word, and the one button (the approved channel-browser mock).
 *  A working browser whose channel tab (`BrowserTab`) is not ready yet says why. */
export function lineState(
  line: BrowserLine,
  channel: string,
  tab: BrowserTab | null = null,
): { dot: BrowserDot; word: string; action: BrowserAction } {
  if (!line.problem && tab && tab.state !== 'ready')
    return { dot: 'off', word: tab.detail || i18n._(msg`Opening the tab`), action: 'show' };
  if (!line.problem) return { dot: 'connected', word: i18n._(msg`Connected`), action: 'show' };
  if (line.problem === 'not_connected') return { dot: 'off', word: i18n._(msg`Not running`), action: 'open' };
  if (line.problem === 'setup_required') return { dot: 'warn', word: i18n._(msg`Needs setup`), action: 'setup' };
  if (line.problem === 'signed_out')
    return { dot: 'warn', word: i18n._(msg`Signed out of ${channel}`), action: 'sign_in' };
  return { dot: 'warn', word: line.status, action: line.verb };
}

export function browserLine(source: DataSource, status: BrowserStatus | null): BrowserLine | null {
  if (!status) return null;
  const pinned = pinnedBrowser(source, status.browsers);
  const isDefault = !pinned;
  const browser = pinned || status.selected || '';
  const row = status.browsers.find((b) => b.id === browser);
  const stored = choiceOf((source.config ?? {}).browser);
  // A browser that is gone has no row: the name it was picked by, else its profile's part of the id.
  const name = row?.name || (pinned && stored?.name !== pinned ? stored?.name : '') || browser.split(':').slice(1).join(':') || browser;
  const parkedOrRetrying = source.isParked || source.isRetrying;
  const problem: BrowserProblem | null =
    (parkedOrRetrying ? fromError(source.error_code) : null) ??
    (!browser
      ? 'not_selected'
      : !row
        ? 'not_found'
        : !row.pickable
          ? 'setup_required'
          : row.state === 'failing' || (row.owner === 'flowpad' && row.state !== 'connected')
            ? 'not_connected'
            : null);
  const detail = ownWords(source.error_detail);
  const words: Record<BrowserProblem, string> = {
    not_selected: i18n._(msg`No browser selected`),
    not_found: i18n._(msg`${name} not found`),
    setup_required: i18n._(msg`${name} needs setup`),
    not_connected: i18n._(msg`${name} not connected`),
    worker_cannot_use: i18n._(msg`The worker cannot use ${name}`),
    signed_out: i18n._(msg`Not signed in`),
    shared: i18n._(msg`${name} is another channel's`),
    account_changed: i18n._(msg`Signed in as another account`),
  };
  const verbs: Record<BrowserVerb, string> = {
    open: i18n._(msg`Open`),
    pick: i18n._(msg`Pick browser`),
    setup: i18n._(msg`Set up`),
    sign_in: i18n._(msg`Sign in`),
  };
  const verb: BrowserVerb = problem ? VERB[problem] : 'pick';
  const working = isDefault
    ? i18n._(msg`Reads through ${name}, the browser selected on this computer. Click to change.`)
    : i18n._(msg`Reads through ${name}. Click to change.`);
  return {
    browser,
    name,
    isDefault,
    problem,
    verb,
    text: problem ? `${words[problem]} · ${verbs[verb]}` : isDefault ? i18n._(msg`${name} · default`) : name,
    title: problem ? detail || words[problem] : working,
    status: problem ? words[problem] : '',
  };
}

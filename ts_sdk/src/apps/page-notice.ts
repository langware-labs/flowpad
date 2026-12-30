/**
 * What a page says, inside itself and never as a toast, about its use of Flowpad: why its key was refused, where its
 * request stands, and that Flowpad is not running.
 */
import type { Refusal } from './page-key';

export const MESSAGES: Record<Refusal, string> = {
  missing: 'This page was opened without permission to use Flowpad. Open it again from Flowpad.',
  unknown:
    "This page's access key is not valid here: it expired, or it came from another computer. Open it again from Flowpad.",
};

const NOTICE = '[data-testid="flowpad-page-error"]';

/** Say, inside the page, why it cannot use Flowpad. Idempotent: one notice per page, and what it says already stays. */
export function showPageStateError(reason: Refusal): void {
  if (typeof document === 'undefined' || document.querySelector(NOTICE)) return;
  showNotice(MESSAGES[reason]);
}

/** The page's one notice, now saying `text`, with a button when there is something the person can do about it. */
export function showNotice(text: string, action?: { label: string; run: () => void }): void {
  let notice = document.querySelector<HTMLElement>(NOTICE);
  if (!notice) {
    notice = document.createElement('div');
    notice.setAttribute('data-testid', 'flowpad-page-error');
    notice.setAttribute('role', 'alert');
    notice.style.cssText =
      'position:fixed;inset:0 0 auto 0;z-index:2147483647;padding:12px 16px;font:14px/1.4 system-ui,sans-serif;' +
      'display:flex;gap:12px;align-items:center;background:#fff3cd;color:#664d03;border-bottom:1px solid #ffda6a';
    (document.body ?? document.documentElement).prepend(notice);
  }
  const said = document.createElement('span');
  said.textContent = text;
  notice.replaceChildren(said);
  if (!action) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = action.label;
  button.style.cssText =
    'flex:none;border:1px solid #664d03;border-radius:6px;background:none;color:inherit;cursor:pointer;padding:3px 10px;font:inherit';
  button.onclick = action.run;
  notice.append(button);
}

const OFFLINE = '[data-testid="flowpad-page-offline"]';

/** Say, inside the page, that Flowpad cannot be reached: a small tag in the corner the user can close. Never blocks the page. */
function showOfflineTag(): void {
  if (typeof document === 'undefined' || document.querySelector(OFFLINE)) return;
  const tag = document.createElement('div');
  tag.setAttribute('data-testid', 'flowpad-page-offline');
  tag.setAttribute('role', 'status');
  tag.style.cssText =
    'position:fixed;right:12px;bottom:12px;z-index:2147483647;display:flex;gap:8px;align-items:center;' +
    'padding:6px 10px;border-radius:6px;font:12px/1.4 system-ui,sans-serif;background:#fff3cd;color:#664d03;' +
    'border:1px solid #ffda6a';
  const text = document.createElement('span');
  text.textContent = "Flowpad isn't running";
  const close = document.createElement('button');
  close.setAttribute('aria-label', 'Close');
  close.textContent = '✕';
  close.style.cssText = 'border:0;background:none;color:inherit;cursor:pointer;padding:0;font:inherit';
  close.onclick = () => tag.remove();
  tag.append(text, close);
  (document.body ?? document.documentElement).append(tag);
}

/** Take the offline tag away. */
function hideOfflineTag(): void {
  if (typeof document !== 'undefined') document.querySelector(OFFLINE)?.remove();
}

/**
 * What the tag goes by: every call's answer; in the app, its live connection (`offlineTagFollows`); on a page that
 * waits for permission, only that waiting (`page-access.ts`) — whatever else the page calls is refused meanwhile.
 */
let follows: 'calls' | 'connection' | 'asking' = 'calls';

/** A call got an answer, so Flowpad is running. */
export function callAnswered(): void {
  if (follows === 'calls') hideOfflineTag();
}

/** A call got no answer, so Flowpad may be down. */
export function callUnanswered(): void {
  if (follows === 'calls') showOfflineTag();
}

/** Flowpad answered the page's request for permission, or did not. */
export function askingAnswered(answered: boolean): void {
  follows = 'asking';
  if (answered) hideOfflineTag();
  else showOfflineTag();
}

interface ConnectionEvents {
  on(event: 'on_open' | 'on_reconnect_failed', listener: () => void): unknown;
}

/**
 * For the app itself, which holds a live connection: show the tag once per outage, when a redial has failed
 * (a drop that reconnects at once stays silent), and take it away when the connection opens.
 */
export function offlineTagFollows(connection: ConnectionEvents): void {
  follows = 'connection';
  let said = false;
  connection.on('on_reconnect_failed', () => {
    if (follows !== 'connection') return;
    if (!said) showOfflineTag();
    said = true;
  });
  connection.on('on_open', () => {
    said = false;
    hideOfflineTag();
  });
}

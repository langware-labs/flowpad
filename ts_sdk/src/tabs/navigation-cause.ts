/**
 * Why the app moved, or why a tab is there — one value per navigation, mirrored by
 * `flow_sdk/schema/data_spec/navigation_cause_spec.py`. Its `id` stays the same through redirects and on the
 * tab the navigation opens, so every log line and the tab's own record name the same event.
 */
import { v4 as uuidv4 } from 'uuid';

import { isElectronShell } from '../utils/runtime';
import { ConnectionManager } from '../websocket';

export interface NavigationCause {
  id: string;
  /** `session`: an agent's session asked. `system`: the app itself, nobody clicked. */
  actor: 'user' | 'session' | 'system' | 'unknown';
  /** How: `click`, `key`, `link`, `toast`, `back`, `url`, `show`, `sync`, … */
  trigger: string;
  /** What exactly: a button's label, a session's id, a redirect's name. */
  source?: string;
  why?: string;
  window?: string;
  at: string;
}

/** What a caller knows about its own navigation; the rest is filled in. */
export type CauseHint = Partial<NavigationCause>;

/** How long one click explains what follows it (the browser's own user-activation window). */
const INPUT_COUNTS_MS = 5000;
const MAX_LABEL = 60;
const CONTROL = 'button,a,[role="menuitem"],[role="tab"],[role="option"],[role="button"],[data-testid]';

interface LastInput {
  target: Element | null;
  key?: string;
  at: number;
  /** One click has one cause: what it prepares (a session switched to Vibe) and the navigation after it. */
  cause?: NavigationCause;
  navigated?: boolean;
}

let lastInput: LastInput | null = null;
/** A script an agent runs in this page: what it opens is the session's doing. */
let script: { cause: CauseHint; since: number } | null = null;

function newCause(hint: CauseHint): NavigationCause {
  const cause = { actor: 'unknown' as const, trigger: '', ...hint };
  return {
    ...cause,
    id: hint.id ?? uuidv4(),
    at: hint.at ?? new Date().toISOString(),
    window: hint.window || `${isElectronShell() ? 'desktop' : 'browser'}:${ConnectionManager.getInstance().id.slice(0, 8)}`,
  };
}

/** The control's own name. Never what was typed: a field answers with its label only. */
function labelOf(target: Element | null): string {
  const field = target?.closest('input,textarea,select,[contenteditable="true"]');
  const control = field ?? target?.closest(CONTROL);
  if (!control) return '';
  const name = control.getAttribute('aria-label') || control.getAttribute('title');
  const text = field ? '' : (control.textContent ?? '');
  return (name || text || control.getAttribute('data-testid') || '').replace(/\s+/g, ' ').trim().slice(0, MAX_LABEL);
}

function recentInput(): LastInput | null {
  if (!lastInput || (script && lastInput.at < script.since)) return null;
  // Both: a press inside an embedded page also makes this one "active", and it is not our last input.
  const recent = performance.now() - lastInput.at < INPUT_COUNTS_MS;
  return recent && navigator.userActivation?.isActive !== false ? lastInput : null;
}

function causeOfInput(input: LastInput): NavigationCause {
  if (input.cause) return input.cause;
  const label = labelOf(input.target);
  const trigger = input.key ? 'key' : input.target?.closest('a[href]') ? 'link' : 'click';
  input.cause = newCause({ actor: 'user', trigger, source: [input.key, label].filter(Boolean).join(' ') });
  return input.cause;
}

/**
 * The cause of what is about to happen: the caller's own (`hint.id`: exactly that one), else the click or
 * key press it follows, else the agent's script running in this page, else `unknown`.
 */
export function causeNow(hint: CauseHint = {}): NavigationCause {
  if (hint.id || (hint.actor && hint.actor !== 'user')) return newCause(hint);
  const input = recentInput();
  if (input) return { ...causeOfInput(input), ...hint };
  return newCause({ ...script?.cause, ...hint });
}

/**
 * `causeNow` for a navigation. A click that already moved the page has an id of its own the second time, and
 * is not what a Back after it was about.
 */
export function causeOfNavigation(hint: CauseHint = {}): NavigationCause {
  const cause = causeNow(hint);
  const input = lastInput;
  if (hint.id || !input?.cause || input.cause.id !== cause.id) return cause;
  if (input.navigated) return newCause(hint.trigger ? { actor: 'user', ...hint } : { ...cause, id: undefined });
  input.navigated = true;
  return cause;
}

/** Runs an agent's script: what it opens is named by `cause`, until the person clicks something. */
export async function duringScript<T>(cause: CauseHint | undefined, run: () => Promise<T>): Promise<T> {
  const mine = { cause: { actor: 'session' as const, ...cause, id: undefined }, since: performance.now() };
  script = mine;
  try {
    return await run();
  } finally {
    if (script === mine) script = null;
  }
}

/** `nav=… by=… trigger=…` — the prefix of every `navigation` line (the backend's `NavigationCause.label`). */
export function causeLabel(cause: NavigationCause): string {
  const said = (['source', 'why'] as const).map((k) => (cause[k] ? ` ${k}=${JSON.stringify(cause[k])}` : '')).join('');
  return `nav=${cause.id.slice(0, 8)} by=${cause.actor} trigger=${cause.trigger || '-'}${said}`;
}

const MODIFIERS = new Set(['Shift', 'Control', 'Alt', 'Meta']);

/** A key as a shortcut's name. A plain letter is typing: that it was a key is all we keep. */
function keyName(e: KeyboardEvent): string {
  const held = [e.metaKey && 'Meta', e.ctrlKey && 'Ctrl', e.altKey && 'Alt'].filter(Boolean);
  return held.length || e.key.length > 1 ? [...held, e.key].join('+') : 'key';
}

/** Remember the last thing the person pressed. It is only read when something opens because of it. */
export function followInput(): void {
  const remember = (e: Event, key?: string) => {
    lastInput = { target: e.target instanceof Element ? e.target : null, key, at: performance.now() };
  };
  window.addEventListener('pointerdown', (e) => remember(e), { capture: true, passive: true });
  window.addEventListener(
    'keydown',
    (e) => {
      if (!MODIFIERS.has(e.key)) remember(e, keyName(e));
    },
    { capture: true, passive: true },
  );
}

export function resetNavigationCauseForTests(): void {
  lastInput = null;
  script = null;
}

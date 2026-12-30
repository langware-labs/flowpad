import { CHANNEL_ACT, type AppAction, type AppCall } from '@sdk/apps/conversation-app';
import { ACTION_TONES, type ActionDone, type IActionSpec } from '@sdk/models/ChannelSpec';
import { mayDo } from './actions';

/** What an app puts in one slot, checked: buttons Flowpad draws, and whether the app itself is drawn there too. */
export interface Widget {
  buttons: AppAction[];
  view: boolean;
}

/** What an app shows (`AppShown`), checked. A host draws the slots it has a place for. */
export interface Shown {
  /** Absent: the channel's own buttons. */
  toolbar?: Widget;
  /** By message id: only messages it put something under. */
  actions: Record<string, Widget>;
  panel: { title: string; badge?: number } | null;
  page: boolean;
  fold: string[];
  /** In the notice of the current message's arrival. Null: a plain notice. */
  notification: (Widget & { text: string }) | null;
}

/** What an app's word is checked against. */
export interface ShownRules {
  /** The messages the app was sent, oldest first. */
  messages: ReadonlySet<string>;
  /** Shipped with Flowpad: its buttons may do what `actions.ts` lists. */
  shipped: boolean;
  /** What the conversation's channel offers. */
  channelActions: readonly IActionSpec[];
}

/** More buttons than this is a mistake, not a toolbar. */
const MAX_BUTTONS = 8;
/** A view is a page of its own, so only the newest messages have one. */
const MAX_VIEWS = 5;
const words = (value: unknown, max: number) => (typeof value === 'string' ? value.trim().slice(0, max) : '');
const isObject = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);

function readCall(value: unknown): AppCall | undefined {
  if (!isObject(value) || typeof value.name !== 'string') return undefined;
  return { name: value.name, args: isObject(value.args) ? value.args : {} };
}

function readDone(value: unknown): ActionDone | undefined {
  if (!isObject(value)) return undefined;
  const label = words(value.label, 60);
  if (!label) return undefined;
  return { label, at: typeof value.at === 'string' && !Number.isNaN(Date.parse(value.at)) ? value.at : undefined };
}

function readAction(value: unknown, rules: ShownRules, verbs: readonly IActionSpec[]): AppAction | null {
  if (!isObject(value)) return null;
  const id = words(value.id, 80);
  const act = readCall(value.act);
  if (act?.name === CHANNEL_ACT) {
    // The channel's verb is drawn as the CHANNEL declares it, with its own question: an app cannot put "Read more"
    // on a merge, nor leave out that it asks first.
    const verb = verbs.find((a) => a.id === act.args?.action);
    return verb ? { ...verb, id: id || verb.id, act } : null;
  }
  const label = words(value.label, 60);
  if (!id || !label || (act && !mayDo(act.name, rules.shipped))) return null;
  const done = readDone(value.done);
  return {
    id,
    label,
    icon_name: words(value.icon_name, 60),
    confirm: words(value.confirm, 300),
    needs_text: value.needs_text === true,
    destructive: value.destructive === true,
    tone: ACTION_TONES.find((tone) => tone === value.tone),
    when: value.when === 'ended' || value.when === 'open' ? value.when : 'any',
    done_mark: words(value.done_mark, 60),
    ...(act ? { act } : {}),
    ...(done ? { done } : {}),
  };
}

/** `verbs`: what of its channel an app may put here. They act on the whole conversation, so never under a message. */
function readActions(value: unknown, rules: ShownRules, verbs: readonly IActionSpec[] = []): AppAction[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  return value
    .map((one) => readAction(one, rules, verbs))
    .filter((one): one is AppAction => !!one && !seen.has(one.id) && !!seen.add(one.id))
    .slice(0, MAX_BUTTONS);
}

function readWidget(value: unknown, rules: ShownRules, verbs?: readonly IActionSpec[]): Widget {
  const said = Array.isArray(value) ? { buttons: value } : isObject(value) ? value : {};
  return { buttons: readActions(said.buttons, rules, verbs), view: said.view === true };
}

function readUnder(value: unknown, rules: ShownRules): Record<string, Widget> {
  const said = isObject(value) ? value : {};
  const under = [...rules.messages].filter((id) => Object.hasOwn(said, id)).map((id) => [id, readWidget(said[id], rules)] as const);
  const views = new Set(under.filter(([, widget]) => widget.view).slice(-MAX_VIEWS).map(([id]) => id));
  return Object.fromEntries(
    under
      .map(([id, widget]) => [id, { ...widget, view: views.has(id) }] as const)
      .filter(([, widget]) => widget.buttons.length || widget.view),
  );
}

/** A line, buttons and a view; with none of them there is nothing to add to the notice. */
function readNotification(value: unknown, rules: ShownRules): Shown['notification'] {
  const widget = { text: isObject(value) ? words(value.text, 300) : '', ...readWidget(value, rules, rules.channelActions) };
  return widget.text || widget.buttons.length || widget.view ? widget : null;
}

/**
 * What the app asked to be shown, as far as it may be. An app's word is data from a page nobody vouches for: a
 * field of the wrong shape is dropped, a message it does not have is dropped, and null means it said nothing usable.
 */
export function readShown(raw: unknown, rules: ShownRules): Shown | null {
  if (!isObject(raw)) return null;
  const known = (id: unknown): id is string => typeof id === 'string' && rules.messages.has(id);
  const title = isObject(raw.panel) ? words(raw.panel.title, 40) : '';
  const badge = isObject(raw.panel) ? raw.panel.badge : undefined;
  return {
    toolbar: raw.toolbar === undefined ? undefined : readWidget(raw.toolbar, rules, rules.channelActions),
    actions: readUnder(raw.actions, rules),
    panel: title ? { title, badge: typeof badge === 'number' && badge > 0 ? Math.floor(badge) : undefined } : null,
    page: raw.page === true,
    fold: Array.isArray(raw.fold) ? [...new Set(raw.fold.filter(known))] : [],
    notification: readNotification(raw.notification, rules),
  };
}

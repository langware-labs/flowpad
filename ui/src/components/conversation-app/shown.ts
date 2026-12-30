import { CHANNEL_ACT, type AppAction, type AppCall, type AppShown } from '@sdk/apps/conversation-app';
import { ACTION_TONES, type ActionDone, type IActionSpec } from '@sdk/models/ChannelSpec';
import { mayDo } from './actions';

/** What an app's word is checked against. */
export interface ShownRules {
  /** The messages the app was sent. */
  messages: ReadonlySet<string>;
  /** Shipped with Flowpad: its buttons may do what `actions.ts` lists. */
  shipped: boolean;
  /** What the conversation's channel offers. */
  channelActions: readonly IActionSpec[];
}

/** More buttons than this is a mistake, not a toolbar. */
const MAX_BUTTONS = 8;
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

/** `verbs`: what of its channel an app may put here. They act on the whole conversation, so only on the toolbar. */
function readActions(value: unknown, rules: ShownRules, verbs: readonly IActionSpec[] = []): AppAction[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  return value
    .map((one) => readAction(one, rules, verbs))
    .filter((one): one is AppAction => !!one && !seen.has(one.id) && !!seen.add(one.id))
    .slice(0, MAX_BUTTONS);
}

/**
 * What the app asked to be shown, as far as it may be. An app's word is data from a page nobody vouches for: a
 * field of the wrong shape is dropped, a message it does not have is dropped, and null means it said nothing usable.
 */
export function readShown(raw: unknown, rules: ShownRules): AppShown | null {
  if (!isObject(raw)) return null;
  const known = (id: unknown): id is string => typeof id === 'string' && rules.messages.has(id);
  const title = isObject(raw.panel) ? words(raw.panel.title, 40) : '';
  const badge = isObject(raw.panel) ? raw.panel.badge : undefined;
  return {
    toolbar: raw.toolbar === undefined ? undefined : readActions(raw.toolbar, rules, rules.channelActions),
    actions: Object.fromEntries(
      Object.entries(isObject(raw.actions) ? raw.actions : {})
        .filter(([id]) => known(id))
        .map(([id, list]) => [id, readActions(list, rules)] as const)
        .filter(([, list]) => list.length),
    ),
    panel: title ? { title, badge: typeof badge === 'number' && badge > 0 ? Math.floor(badge) : undefined } : null,
    page: raw.page === true,
    fold: Array.isArray(raw.fold) ? [...new Set(raw.fold.filter(known))] : [],
  };
}

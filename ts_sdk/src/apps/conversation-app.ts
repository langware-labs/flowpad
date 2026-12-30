/**
 * A conversation app: a nano-app that works with the conversation it is shown beside. It is handed the messages,
 * and it answers with DATA; Flowpad draws the buttons, the fold line and the tab, and the app draws only its own
 * views.
 *
 * ```js
 * const app = await conversationApp.start();
 * app.onMessages(({ all, changed, removed, current }) => app.show({
 *   toolbar: [{ id: 'close', label: 'Close' }],            // buttons on the whole conversation
 *   actions: { [messageId]: [{ id: 'rerun', label: 'Run again' }] },   // under one message: buttons, or a widget
 *   panel: { title: 'Findings', badge: 3 },                // or null: nothing to show beside the chat
 *   page: true,                                            // it has a full page for this conversation
 *   fold: [messageId2],                                    // drawn as one line that opens in place
 *   notification: { buttons: [{ id: 'later', label: 'Later' }] },      // in the notice of the current message
 * }));
 * app.onAction(({ id, messageId }) => app.proposeReply('…'));        // the person presses Send
 * ```
 *
 * Built on a nano-app and nothing else (`nano-core.ts`): this file reaches no backend.
 */
import type { ActionButton, IActionSpec } from '../models/ChannelSpec';
import type { ItReplyMeta, ItRequestMeta } from '../entities/agent';
import type { IMessageMark, IssueReplyMeta } from '../entities/flow-message';
import type { PageAccessRequest } from './page-access';
import type { NanoApp } from './nano-core';
import type { NanoSlot } from './nano-protocol';

/** One message as an app reads it. */
export interface AppMessage {
  id: string;
  text: string;
  sender_id: string;
  sender_name: string;
  /** Written by the person looking at it. */
  mine: boolean;
  /** When it was sent (ISO). */
  at: string;
  /** What it is (`FlowMessageKind`): a person's words, a help request, what an automation answered. */
  kind: string;
  /** The names of the files it carries that are on this computer. */
  files: string[];
  /** What it did (approved, merged), when its channel says so. */
  mark: IMessageMark | null;
  /** The typeids it carries. */
  entities: string[];
  /** The issue it is about, in a Monitoring conversation. */
  issue: IssueReplyMeta | null;
  it_request: ItRequestMeta | null;
  it_reply: ItReplyMeta | null;
  /** The page on this computer it is about, in App access: its last request to use Flowpad. */
  page_access: PageAccessRequest | null;
}

/** The conversation as an app reads it. */
export interface AppConversation {
  id: string;
  title: string;
  kind: string;
  /** What it is of, where its channel says so: `trigger-<id>` for an automation's. */
  source_id: string;
  /** It ended: a merged pull request, a call hung up. */
  ended: boolean;
  /** What its channel lets a person do to the whole conversation. */
  actions: IActionSpec[];
}

/** One update: the first carries every loaded message in `changed`, later ones only what moved. */
export interface MessagesUpdate {
  conversation: AppConversation;
  /** Every message loaded now, oldest first. */
  all: AppMessage[];
  /** New and edited messages. */
  changed: AppMessage[];
  /** The ids of deleted ones. */
  removed: string[];
  /** The message the person is on: the one they clicked, else the newest. Null in an empty conversation. */
  current: AppMessage | null;
}

/** Something Flowpad does for the app, by name. It refuses what the app may not do. */
export interface AppCall {
  name: string;
  args?: Record<string, unknown>;
}

/** A button Flowpad draws for the app: the channel's own shape, so both are drawn by one toolbar. With `act`
 *  Flowpad does that itself on the press, and the app hears the press (`onAction`) once it is done. */
export type AppAction = ActionButton & { act?: AppCall };

/** What an app puts in a slot: buttons, as data that Flowpad draws; a view, the app itself in a frame there; or both. */
export interface AppWidget {
  buttons?: AppAction[];
  /** Draw the app's template for the slot (its `block` under a message). */
  view?: boolean;
}

/** What the app wants shown for this conversation and the message the person is on: it decides per slot, and what it
 *  leaves out is not drawn. Where buttons may stand, a list is short for `{ buttons: [...] }`. */
export interface AppShown {
  /** Buttons on the whole conversation. Left out: the channel's own. */
  toolbar?: AppAction[] | { buttons: AppAction[] };
  /** Under a message, by its id. Its view is the app with that message as `current`; the newest few have one. */
  actions?: Record<string, AppAction[] | AppWidget>;
  /** The app's tab beside the chat; null while there is nothing to show. */
  panel?: { title: string; badge?: number } | null;
  /** It has something to show on its full page here, so the person is offered to open it. */
  page?: boolean;
  /** In the notice that says the current message arrived. There the app is handed that message alone, and its view is
   *  the `notification` template, else the `block`. */
  notification?: ({ text?: string } & AppWidget) | null;
  /** Messages drawn as one line. The person opens it in place; nothing is removed. */
  fold?: string[];
}

/** A button of the app was pressed. */
export interface AppActionEvent {
  id: string;
  /** The message it was under; absent for the toolbar. */
  messageId?: string;
  /** What the person wrote, for an action that asks (`needs_text`). */
  text?: string;
}

/** The names of what crosses between a conversation app and Flowpad, over a nano-app's events and output. */
export const APP_MESSAGES = 'conversation.messages';
export const APP_ACTION = 'conversation.action';
export const APP_ACTION_FAILED = 'conversation.action-failed';
export const APP_SHOW = 'conversation.show';
export const APP_REPLY = 'conversation.reply';
export const APP_CALL = 'conversation.call';
export const APP_CALL_DONE = 'conversation.call-done';

/** What Flowpad does for any app: a verb of the conversation's channel, on a button of the app's
 *  toolbar or of an arrival's notice. */
export const CHANNEL_ACT = 'channel.act';

/** The answer to a call: `value`, or why not. */
export interface AppAnswer {
  call: number;
  value?: unknown;
  error?: string;
}

export interface ConversationApp {
  slot: NanoSlot;
  /** The app's own `words` in the person's language, each `{name}` in them filled from `values`. An app that comes
   *  with no translation says what it wrote. */
  text(words: string, values?: Record<string, unknown>): string;
  saved: unknown;
  save(data: unknown): Promise<void>;
  /** Hear the messages: everything loaded at once, then every change. A late listener hears what is loaded. */
  onMessages(handler: (update: MessagesUpdate) => void): void;
  /** Hear a press of one of the app's buttons. What the handler throws is said beside the button. */
  onAction(handler: (event: AppActionEvent) => unknown): void;
  /** What to show from now on; replaces what the app showed before. */
  show(shown: AppShown): void;
  /** Put `text` before the person as an answer. Only their own Send sends it. */
  proposeReply(text: string): void;
  /** Ask Flowpad to do something by name and answer it. It refuses what this app may not do. */
  act(name: string, args?: Record<string, unknown>): Promise<unknown>;
  /** Open the app's full page. */
  openPage(): void;
}

/** What crosses under `conversation.messages`. */
export interface MessagesBatch {
  conversation: AppConversation;
  /** Everything follows: forget what was held. */
  reset: boolean;
  changed: AppMessage[];
  removed: string[];
  /** The id of the message the person clicked; empty: they are on the newest. */
  current: string;
}

/** Flowpad did not do what the app asked (`act`). One nobody catches is said to the person; the app goes on. */
export class NotDone extends Error {}

const reason = (error: unknown) => String((error as Error)?.message ?? error);

/** A conversation app over a started nano-app. */
export function conversationAppOf(nano: NanoApp): ConversationApp {
  const held = new Map<string, AppMessage>();
  let conversation: AppConversation | null = null;
  let current = '';
  let hear: ((update: MessagesUpdate) => void) | null = null;
  let press: ((event: AppActionEvent) => unknown) | null = null;
  let calls = 0;
  const waiting = new Map<number, { resolve: (value: unknown) => void; reject: (error: Error) => void }>();
  const tell = (changed?: AppMessage[], removed: string[] = []) => {
    if (!conversation) return;
    const all = [...held.values()].sort((a, b) => a.at.localeCompare(b.at));
    hear?.({ conversation, all, changed: changed ?? all, removed, current: held.get(current) ?? all.at(-1) ?? null });
  };

  nano.on(APP_MESSAGES, (data) => {
    const batch = data as MessagesBatch;
    if (batch.reset) held.clear();
    batch.removed.forEach((id) => held.delete(id));
    batch.changed.forEach((message) => held.set(message.id, message));
    ({ conversation, current } = batch);
    tell(batch.changed, batch.removed);
  });
  nano.on(APP_ACTION, (data) => {
    void Promise.resolve()
      .then(() => press?.(data as AppActionEvent))
      .catch((error) => nano.emit(APP_ACTION_FAILED, { error: reason(error) }));
  });
  nano.on(APP_CALL_DONE, (data) => {
    const { call, value, error } = data as AppAnswer;
    const asked = waiting.get(call);
    waiting.delete(call);
    if (error !== undefined) asked?.reject(new NotDone(error));
    else asked?.resolve(value);
  });

  const translated = (nano.input?.value.texts ?? {}) as Record<string, string>;

  return {
    slot: nano.slot,
    text: (words, values = {}) =>
      (translated[words] ?? words).replace(/\{(\w+)\}/g, (whole, name) => (name in values ? String(values[name]) : whole)),
    saved: nano.saved,
    save: nano.save,
    onMessages(handler) {
      hear = handler;
      tell();
    },
    onAction: (handler) => void (press = handler),
    show: (shown) => nano.emit(APP_SHOW, shown),
    proposeReply: (text) => nano.emit(APP_REPLY, { text }),
    act: (name, args = {}) =>
      new Promise((resolve, reject) => {
        const call = ++calls;
        waiting.set(call, { resolve, reject });
        nano.emit(APP_CALL, { call, name, args });
      }),
    openPage: () => nano.open('page'),
  };
}

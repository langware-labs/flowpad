import type { AddressKind } from './ContactProfile';

/**
 * What a conversation's channel is — mirrors `ChannelSpec` (flow_sdk/schema/data_spec/channel_spec.py),
 * computed by the backend from `Conversation.channel`. Surfaces read these traits; none of them
 * tests a channel's name or treats a missing channel as "ours".
 */
export const ChannelTransport = {
  /** Flowpad's own chat, through the hub conversation. */
  Flowpad: 'flowpad',
  /** The data source the conversation was projected from. */
  Source: 'source',
} as const;
export type ChannelTransport = (typeof ChannelTransport)[keyof typeof ChannelTransport];

/** A verb the channel offers on a whole conversation (approve a pull request, close an issue) —
 *  mirrors `ActionSpec` on the backend. The surface renders it; the channel carries it out. */
export interface IActionSpec {
  id: string;
  label: string;
  icon_name?: string;
  /** Ask this question before acting. */
  confirm?: string;
  /** The action takes a sentence from the person (a review comment, a reason). */
  needs_text?: boolean;
  destructive?: boolean;
  /** Its colour. Without one it is plain, and a destructive action is `bad`. */
  tone?: ActionTone;
  /** When the action is offered: on an open conversation (default), an ended one, or always. */
  when?: 'open' | 'ended' | 'any';
  /** The message mark key that says it is done: when the newest message the signed-in account sent
   *  carries it, the action is drawn as done instead of a button. Empty: never done. */
  done_mark?: string;
  /** It ends the conversation (a call: hang up; a pull request: merge or close). */
  ends?: boolean;
}

/** What a button's colour says: the tint and the edge, never the words (`--tone-*` in `styles/index.css`). */
export const ACTION_TONES = ['good', 'warn', 'bad', 'info'] as const;
export type ActionTone = (typeof ACTION_TONES)[number];

/** A button whose work is done is drawn as this and takes no press: "✓ Resolved · 5m ago". */
export interface ActionDone {
  label: string;
  /** When (ISO). */
  at?: string;
}

/** A button as data: whoever says it, one component draws it (`components/action-buttons/`). */
export type ActionButton = IActionSpec & { done?: ActionDone };

export interface IChannelSpec {
  name: string;
  title: string;
  icon_name?: string;
  /** Whether a row in this channel wears a source chip. Flowpad's own chat does not. */
  chip: boolean;
  /** The channel a conversation is born with (replaced when a source claims it). */
  home: boolean;
  transport: ChannelTransport;
  /** What people's addresses are here: what makes two of them one person (`personKey`). */
  address_kind?: AddressKind;
  accepts_attachments: boolean;
  /** A person can answer ONE message here (the surface offers Reply). False for a channel that
   *  only speaks (a phone line) or only records (a harness transcript). */
  replies?: boolean;
  /** A reply to one message quotes it where the recipient reads (WhatsApp, Telegram); false: the
   *  reply only lands in that message's thread (email, Slack) — say "Reply in thread". */
  quotes?: boolean;
  /** People can put an emoji on a message here, and so can we. */
  reacts?: boolean;
  /** A calendar invite that arrives here can be answered Yes / No / Maybe. */
  answers_invites?: boolean;
  /** Whether a person can be added to a conversation here: `recipients` copies them on the next
   *  reply (email), `none` (or absent) cannot. */
  people?: 'none' | 'recipients';
  needs_cloud_login: boolean;
  hosts_sessions: boolean;
  /** Verbs on the whole conversation this channel offers. */
  actions?: IActionSpec[];
  /** The conversation app that draws this channel's conversations: a shipped one by name, or the web app in the
   *  channel's own folder by its typeid here; empty for a plain one. */
  app?: string;
  /** A conversation here opens on its app's full page; the messages are one click away. */
  opens_on_app?: boolean;
}

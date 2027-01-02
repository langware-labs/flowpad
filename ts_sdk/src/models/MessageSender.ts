import type { AddressKind, PersonRef } from './ContactProfile';

/**
 * Who wrote a message — mirrors `MessageSender` (flow_sdk/schema/data_spec/message_sender_spec.py).
 * The backend types it at projection time; `senderOf` reads it, and parses the `sender_id` wire
 * string only for a row that carries no typed sender (a hub runtime's messages). No surface parses
 * `sender_id` itself.
 */
export const SenderKind = {
  /** A person using Flowpad — `id` is their local or cloud user id. */
  User: 'user',
  /** An Agent speaking through a channel it holds — `id` is the Agent's id. */
  Agent: 'agent',
  /** Somebody on a channel — `channel` and `address`. */
  External: 'external',
} as const;
export type SenderKind = (typeof SenderKind)[keyof typeof SenderKind];

export interface IMessageSender {
  kind: SenderKind;
  id?: string;
  channel?: string;
  address?: string;
}

/** The sender a `sender_id` wire string names — the TS twin of `MessageSender.from_wire`:
 *  `<user id>` / `agent:<id>` / `<channel>:<address>` (`unknown` = no address). */
function fromWire(senderId: string | null | undefined): IMessageSender | null {
  const text = (senderId ?? '').trim();
  if (!text) return null;
  const at = text.indexOf(':');
  if (at < 0) return { kind: SenderKind.User, id: text };
  const head = text.slice(0, at);
  const tail = text.slice(at + 1);
  if (head === 'agent') return { kind: SenderKind.Agent, id: tail };
  return { kind: SenderKind.External, channel: head, address: tail === 'unknown' ? '' : tail };
}

/** The typed sender of a message, or null when it names nobody. */
export function senderOf(message: {
  sender?: IMessageSender | null;
  sender_id?: string | null;
}): IMessageSender | null {
  return message.sender ?? fromWire(message.sender_id);
}

/** Whether the message was opened from a file: nobody vouches for who wrote it, and its `sender_name` is only what the
 *  file says — `MessageSender.is_file`. */
export function openedFromFile(message: { sender?: IMessageSender | null; sender_id?: string | null }): boolean {
  const sender = senderOf(message);
  return sender?.kind === SenderKind.External && sender.channel === 'file';
}

/** Whether an agent wrote the message. A hub row's `sender_id` is a bare id for a person and an agent alike; the row's
 *  author (`created_by_principal`, a typeid) tells them apart. */
export function agentWrote(message: {
  sender?: IMessageSender | null;
  sender_id?: string | null;
  created_by_principal?: string | null;
}): boolean {
  if (senderOf(message)?.kind === SenderKind.Agent) return true;
  return !!message.sender_id && message.created_by_principal === `identity-${message.sender_id}`;
}

/**
 * Who wrote a message, as a person a contact can be found by: their account on an outside channel, else their hub id
 * (with the roster's email for it). `kind` is what the channel's addresses are (`channel_spec.address_kind`). Null for
 * an agent, and for a message that names nobody.
 */
export function personOf(
  message: {
    sender?: IMessageSender | null;
    sender_id?: string | null;
    sender_name?: string | null;
  },
  kind?: AddressKind | null,
  members?: PersonRef[] | null,
): PersonRef | null {
  const name = message.sender_name ?? null;
  const sender = senderOf(message);
  if (sender?.kind === SenderKind.External && sender.address)
    return { name, channel: sender.channel, address: sender.address, address_kind: kind };
  if (sender?.kind !== SenderKind.User || !sender.id) return null;
  return { name, user_id: sender.id, email: members?.find((m) => m.user_id === sender.id)?.email };
}

/** The hub user id behind a help-desk ticket message. A copy that arrived through a data source names its sender as
 *  `<channel>:<hub user id>`, the mirrored one as the bare id; both are the same person. Read from the wire string:
 *  the typed sender of our own message is the local user, not the hub one. */
export function ticketSenderId(message: { sender_id?: string | null }): string | null {
  const sender = fromWire(message.sender_id);
  return (sender?.kind === SenderKind.External ? sender.address : sender?.id) || null;
}

/** Whether this machine wrote the message: one of our user ids, or an Agent we host —
 *  `MessageSender.authored_by`. */
export function authoredBy(sender: IMessageSender | null, selfIds: ReadonlyArray<string | null | undefined>): boolean {
  if (!sender) return false;
  if (sender.kind === SenderKind.Agent) return true;
  return sender.kind === SenderKind.User && !!sender.id && selfIds.includes(sender.id);
}

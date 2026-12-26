/**
 * Who a person is, by their accounts — mirrors `ContactProfile` and `person_key`
 * (flow_sdk/schema/data_spec/contact_profile_spec.py). Two people are one person when they share a key:
 * no surface compares addresses itself.
 */
import { normalizeEmail } from '../utils/utils';

/** One account of a person on a channel: the same `channel` + `address` pair a message's sender carries. */
export interface IContactProfile {
  /** The conversation channel the address belongs to (`Conversation.channel`). */
  channel: string;
  /** The person as the channel addresses them: an email address, a phone number, a handle. */
  address: string;
  /** What the channel called them, when it said. */
  name?: string | null;
}

/** What a channel's addresses are — mirrors `AddressKind`; a conversation's own is `channel_spec.address_kind`. */
export const AddressKind = {
  /** A name that means something on this channel only. */
  Handle: 'handle',
  Email: 'email',
  Phone: 'phone',
  /** A Flowpad user's hub id. */
  Flowpad: 'flowpad',
} as const;
export type AddressKind = (typeof AddressKind)[keyof typeof AddressKind];

/** Whatever a surface knows of a person: enough of it finds them among the user's contacts. */
export interface PersonRef {
  name?: string | null;
  /** A Flowpad member's hub id. */
  user_id?: string | null;
  email?: string | null;
  /** Somebody on an outside channel: the channel, their address on it, and what that channel's addresses are. */
  channel?: string | null;
  address?: string | null;
  address_kind?: AddressKind | null;
}

/** Compare-form of an address — the TS twin of `fold_address`: the rule `normalizeEmail` applies. */
export const foldAddress = (address: string | null | undefined): string => normalizeEmail(address) ?? '';

/**
 * Who `address` on `channel` is — the twin of Python's `person_key`; `tests/fixtures/person_keys.json` holds the
 * cases both are tested on. `''` names nobody.
 */
export function personKey(kind: AddressKind, channel: string, address: string | null | undefined): string {
  const folded = foldAddress(address);
  if (!folded) return '';
  if (kind === AddressKind.Phone) {
    const number = folded.replace(/[\s().-]/g, '').replace(/^\+/, '');
    return /^[0-9]+$/.test(number) ? `phone:${number}` : `${channel}:${folded}`;
  }
  if (/^[^\s@]+@[^\s@]+$/.test(folded)) return `email:${folded}`;
  return kind === AddressKind.Flowpad ? `flowpad:${folded}` : `${channel}:${folded}`;
}

/** This very account: `address` as `channel` writes it, before asking whose it is elsewhere. */
export const accountKey = (channel: string, address: string | null | undefined): string =>
  personKey(AddressKind.Handle, channel, address);

/** A person in any of the shapes the app holds one: a `PersonRef`, a roster row, a picked participant, a `User` row
 *  (whose own keys the backend computed), an email. */
export type AnyPerson = PersonRef & { id?: string | null; profiles?: IContactProfile[]; person_keys?: string[] };

/** Every key a person is known by, the most telling first; empty for a bare name. */
export function personKeys(person: AnyPerson | string | null | undefined): string[] {
  const p: AnyPerson = typeof person === 'string' ? { email: person } : (person ?? {});
  return [
    ...new Set([
      personKey(AddressKind.Flowpad, '', p.user_id),
      personKey(AddressKind.Flowpad, '', p.id),
      personKey(AddressKind.Email, '', p.email),
      ...(p.channel
        ? [accountKey(p.channel, p.address), personKey(p.address_kind || AddressKind.Handle, p.channel, p.address)]
        : []),
      ...(p.profiles ?? []).map((a) => accountKey(a.channel, a.address)),
      ...(p.person_keys ?? []),
    ]),
  ].filter(Boolean);
}

/** Whether two of them are one person: they share a key, and are not two Flowpad accounts. A bare name is nobody. */
export function samePerson(a: AnyPerson | string | null | undefined, b: AnyPerson | string | null | undefined): boolean {
  const keys = new Set(personKeys(a));
  const shared = personKeys(b).filter((key) => keys.has(key));
  const twoAccounts = [a, b].every((p) => typeof p === 'object' && !!p?.user_id);
  return shared.some((key) => !twoAccounts || key.startsWith('flowpad:'));
}

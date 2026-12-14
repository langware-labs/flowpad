/**
 * One way a contact is reached on a channel — mirrors `ContactProfile`
 * (flow_sdk/schema/data_spec/contact_profile_spec.py). The same `channel` + `address` pair a
 * channel message's sender carries, so a participant is matched to a contact by value.
 */
import { normalizeEmail } from '../utils/utils';

export interface IContactProfile {
  /** The conversation channel the address belongs to (`Conversation.channel`). */
  channel: string;
  /** The person as the channel addresses them: an email address, a phone number, a handle. */
  address: string;
  /** What the channel called them, when it said. */
  name?: string | null;
}

/** Compare-form of an address — the TS twin of `fold_address`: the rule `normalizeEmail` applies. */
export const foldAddress = (address: string | null | undefined): string => normalizeEmail(address) ?? '';

/** Whether `profile` (a person's profile, or a room) is `address` on `channel`. */
export const sameProfile = (profile: { channel: string; address: string }, channel: string, address: string): boolean =>
  profile.channel === channel && foldAddress(profile.address) === foldAddress(address);

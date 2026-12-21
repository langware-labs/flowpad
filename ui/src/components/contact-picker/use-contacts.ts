import { useMemo } from 'react';
import {
  ConversationParticipant,
  type IContactProfile,
  normalizeEmail,
  QueryRequest,
  User,
} from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';

/** Shared email shape check, used by every recipient-entry surface. */
export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/**
 * Build a ConversationParticipant from a contact User. Carry the contact's
 * identity so a contact known only by hub id (no email) is still selectable:
 * prefer the foreign hub ``user_id``, else the local entity ``id`` for a remote
 * contact. A purely-local contact (has email, no hub id) carries none.
 */
export function participantFromContact(u: User): ConversationParticipant {
  const participant: ConversationParticipant = {
    email: normalizeEmail(u.email),
    name: u.name ?? null,
  };
  const hubId = u.user_id || (u.remote ? u.id : undefined);
  if (hubId) {
    participant.user_id = hubId;
  }
  return participant;
}

/**
 * The single contact source: all known ``User`` entities minus ``excludeUserId``
 * (typically the local user). Shared by ContactPicker (typeahead) and
 * AddressBookButton (checkbox multi-select) so they list the same people.
 */
export function useContacts(
  excludeUserId?: string | null,
  enabled: boolean = true,
): { contacts: User[]; refetch: () => void } {
  const usersRequest = useMemo(() => new QueryRequest({ type: User.type }), []);
  const { data: allUsers = [], refetch } = useEntitiesQuery<User>(usersRequest, { enabled });
  const contacts = useMemo(
    // The excluded user is named by their hub id or by their row's own id: callers hold either.
    () => allUsers.filter((u) => !excludeUserId || (u.id !== excludeUserId && u.user_id !== excludeUserId)),
    [allUsers, excludeUserId],
  );
  return { contacts, refetch };
}

/** Filter contacts by a name/email query (case-insensitive). Empty → all. */
export function filterContacts(contacts: User[], query: string): User[] {
  const q = query.trim().toLowerCase();
  if (!q) return contacts;
  return contacts.filter(
    (u) =>
      (u.name ?? '').toLowerCase().includes(q) ||
      (u.email ?? '').toLowerCase().includes(q) ||
      (u.profiles ?? []).some((p) => p.address.toLowerCase().includes(q) || (p.name ?? '').toLowerCase().includes(q)),
  );
}

/** A contact known only by channel profiles: no email and no hub id, so only a channel reaches them. */
export function isChannelOnly(u: User): boolean {
  const p = participantFromContact(u);
  return !p.email && !p.user_id && (u.profiles ?? []).length > 0;
}

/** A contact on one of their channel profiles: the person that channel addresses. */
export function participantFromProfile(u: User, profile: IContactProfile): ConversationParticipant {
  return { name: u.name ?? profile.name ?? null, email: null, user_id: null, channel: profile.channel, address: profile.address };
}

import { useMemo } from 'react';
import {
  ContactsGroup,
  QueryRequest,
  participantFromAccount,
  participantKey,
  samePerson,
  type ConversationParticipant,
  type User,
} from '@sdk';
import { findContact } from '@src/components/contacts/person';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { combineGroups } from './computed-groups';
import { useComputedGroups } from './use-computed-groups';
import { participantOn, type ContactChannel } from './use-contacts';

/**
 * All contacts groups: computed groups (frontend-derived rosters like
 * "Project Members") pinned first, then the stored address-book groups
 * created from the stream inbox. Feeds the ContactPicker's group rows — selecting a
 * group bulk-adds its members as individual participants.
 */
export function useContactsGroups(enabled: boolean = true): { groups: ContactsGroup[]; refetch: () => void } {
  const request = useMemo(() => new QueryRequest({ type: ContactsGroup.type }), []);
  const { data = [], refetch } = useEntitiesQuery<ContactsGroup>(request, { enabled });
  const computed = useComputedGroups(enabled);
  const groups = useMemo(() => combineGroups(computed, data), [computed, data]);
  return { groups, refetch: () => void refetch() };
}

/** Filter groups by a name query (case-insensitive). Empty → all. */
export function filterGroups(groups: ContactsGroup[], query: string): ContactsGroup[] {
  const q = query.trim().toLowerCase();
  if (!q) return groups;
  return groups.filter((g) => (g.displayName ?? '').toLowerCase().includes(q));
}

/**
 * A group's members as a conversation on `on` takes them, those it cannot reach left out: each through their contact
 * when the user has one, else by the account the group keeps. `null` is Flowpad itself; left out: no conversation yet,
 * everybody.
 */
export function membersOf(
  group: ContactsGroup,
  contacts: User[],
  on: ContactChannel | null | undefined,
): ConversationParticipant[] {
  return group.contacts.flatMap((account) => {
    const contact = findContact(contacts, account);
    const reached = contact && participantOn(contact, on);
    if (reached) return [{ ...reached, name: contact.name ?? account.name ?? null }];
    const member = participantFromAccount(account);
    const takes = on === undefined || (on ? on.channel === member.channel : !member.channel);
    return takes ? [member] : [];
  });
}

/**
 * Merge a group's members into a participant selection, each
 * person once — the "add a few members together" expansion.
 * `excludeUserId` drops that user (computed rosters like Project Members
 * include self).
 */
export function mergeGroupMembers(
  current: ConversationParticipant[],
  members: ConversationParticipant[],
  excludeUserId?: string | null,
): ConversationParticipant[] {
  const next = [...current];
  for (const member of members) {
    if (excludeUserId && member.user_id === excludeUserId) continue;
    if (!participantKey(member) || next.some((held) => samePerson(held, member))) continue;
    next.push(member);
  }
  return next;
}

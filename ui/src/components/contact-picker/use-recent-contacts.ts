import { useMemo } from 'react';
import { type Conversation, User } from '@sdk';
import { findContact } from '@src/components/contacts/person';
import { useRecentConversations } from '@src/hooks/use-recent-conversations';

/** How many recent contacts the picker pins above the full list. */
export const RECENT_CONTACTS_LIMIT = 5;

/**
 * The contacts of the most recent conversations, newest first, each once, at most `limit`.
 * `conversations` arrive newest first.
 */
export function recentContacts(
  contacts: User[],
  conversations: Conversation[],
  limit: number = RECENT_CONTACTS_LIMIT,
): User[] {
  const recent: User[] = [];
  for (const conversation of conversations) {
    for (const member of conversation.members ?? []) {
      const contact = findContact(contacts, { user_id: member.user_id, email: member.email });
      if (!contact || recent.includes(contact)) continue;
      recent.push(contact);
      if (recent.length === limit) return recent;
    }
  }
  return recent;
}

/** The people of the user's latest open conversations, out of `contacts` — the picker's "recent" rows. */
export function useRecentContacts(contacts: User[], enabled: boolean): User[] {
  const conversations = useRecentConversations(enabled, { limit: 30 });
  return useMemo(() => recentContacts(contacts, conversations), [contacts, conversations]);
}

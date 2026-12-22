import { useCallback, useMemo } from 'react';
import {
  dataContext,
  REMOTE_CONTROL_ASSISTANT_NAME,
  REMOTE_CONTROL_CHANNEL,
  User,
  contactFromMember,
  isValidUuid,
  type ContactRef,
  type Conversation,
  type DataSource,
  type TypeId,
} from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { addPersonContact, findContact } from '@src/components/contacts/person';
import { isListedChannel, sourcesQuery, useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { personName } from '@src/components/conversation/participant-display';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useMembers } from '@src/hooks/use-members';

/** One person in a conversation, on any channel: what every surface draws a participant from. */
export interface Participant {
  key: string;
  name: string;
  /** The person as their channel addresses them: an email address, a phone number, a handle. */
  address: string;
  /** The conversation channel the address belongs to. */
  channel: string;
  /** A Flowpad member's hub id; absent for somebody on an outside channel. */
  userId?: string;
  /** The user's own contact for this person, when they have one. */
  saved?: User;
  trusted: boolean;
  isSelf: boolean;
  /**
   * What the participant is: a person, or an agent / a team / an organization holding a place in the
   * conversation. Its name opens this; only a person is trusted, or attached to a project.
   */
  contact: ContactRef;
}

/** Whether a participant is a person: the only kind the user trusts, or attaches to a project. */
export const isPerson = (p: Participant): boolean => p.contact.kind === 'person';

/** The address to draw beside a participant's name; null when it says nothing more: the name itself, or an id. */
export const readableAddress = (p: Participant): string | null =>
  p.address && p.address !== p.name && !isValidUuid(p.address) ? p.address : null;

/**
 * The people of a conversation in ONE shape: a channel conversation's `participants`, a Flowpad
 * conversation's member roster — each joined to the user's contacts, which is where trust lives.
 * The join is live: trusting a contact re-renders every line that shows them.
 */
export function useParticipants(
  conversation: Conversation | null | undefined,
  typeId: TypeId | null,
  /** Off where trust is not drawn: the contacts are not read. */
  withTrust = true,
): Participant[] {
  const isChannel = !!conversation?.isChannel;
  const { members } = useMembers(isChannel ? null : typeId);
  const { contacts } = useContacts(undefined, withTrust);
  const { localUser } = useLocalUser();
  const { cloudUser } = useAuth();
  // Every id this account goes by: the cloud user, and the backend's local user.
  const cloudId = cloudUser?.id;
  const localId = localUser?.id;
  const bootstrapId = dataContext.bootstrapInfo?.user?.id;
  const channel = conversation?.channel ?? '';
  const profiles = conversation?.participants;
  const addresses = conversation?.address;

  return useMemo(() => {
    const isMe = (id: string | null | undefined) => !!id && [cloudId, localId, bootstrapId].includes(id);
    if (isChannel) {
      // A conversation stamped before names were kept has only its bare addresses.
      const people = profiles?.length
        ? profiles
        : (addresses ?? []).map((address) => ({ channel, address, name: null }));
      return people.map((p) => {
        const contact = findContact(contacts, { channel: p.channel, address: p.address });
        const name = (p.name ?? contact?.name ?? '').trim() || p.address;
        return {
          key: `${p.channel}:${p.address}`,
          name,
          address: p.address,
          channel: p.channel,
          saved: contact,
          trusted: !!contact?.trusted,
          // A help desk addresses its people by hub id, the user among them.
          isSelf: isMe(p.address),
          contact: { kind: 'person', name, channel: p.channel, address: p.address },
        };
      });
    }
    if (channel === REMOTE_CONTROL_CHANNEL) {
      // A machine's Remote control conversation is its owner and the assistant on the machine, nobody else.
      const email = cloudUser?.email ?? '';
      const name = (cloudUser?.name ?? localUser?.name ?? '').trim() || email;
      return [
        { key: 'me', name, address: email, channel, trusted: true, isSelf: true, contact: { kind: 'person', name, email } },
        {
          key: 'assistant',
          name: REMOTE_CONTROL_ASSISTANT_NAME,
          address: '',
          channel,
          trusted: true,
          isSelf: false,
          contact: { kind: 'agent', name: REMOTE_CONTROL_ASSISTANT_NAME },
        },
      ];
    }
    return members.map((m, i) => {
      const member = contactFromMember(m);
      const person = member.kind === 'person';
      const saved = person ? findContact(contacts, { user_id: m.user_id, email: m.email }) : undefined;
      const name = person ? personName(m) : (m.name ?? '').trim() || personName(m);
      return {
        key: m.user_id || (typeof m.id === 'string' && m.id) || m.email || String(i),
        name,
        address: m.email ?? '',
        channel,
        userId: m.user_id ?? undefined,
        saved,
        // An agent, a team: added by a member, trusted through them — no trust mark of its own.
        trusted: person ? !!saved?.trusted : true,
        isSelf: isMe(m.user_id) || saved?.uname === 'local',
        contact: { ...member, name },
      };
    });
  }, [isChannel, profiles, addresses, members, contacts, channel, cloudId, localId, bootstrapId, cloudUser, localUser]);
}

/** The user's trust in a person: trust a participant (added to the contacts when new), or flip a contact. */
export function useTrust() {
  const trust = useCallback(async (p: Participant): Promise<void> => {
    if (p.saved) return p.saved.setTrusted(true);
    if (p.contact.kind === 'person') await addPersonContact(p.contact, true);
  }, []);
  return { trust };
}

/** The channels a profile can be on: every message channel the user has connected. */
export function useProfileChannels(): string[] {
  const { data: sources = [] } = useEntitiesQuery<DataSource>(sourcesQuery);
  const { specFor } = useSourceSpecs();
  return useMemo(
    () =>
      [
        ...new Set(
          sources
            .filter((s) => isListedChannel(s, specFor(s.provider)))
            .map((s) => (s.channel ?? '').trim().toLowerCase()),
        ),
      ].sort(),
    [sources, specFor],
  );
}

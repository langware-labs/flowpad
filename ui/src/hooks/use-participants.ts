import { useCallback, useMemo } from 'react';
import {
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
import { addPersonContact, usePeople } from '@src/components/contacts/person';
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
export const readableAddress = (p: Pick<Participant, 'name' | 'address'>): string | null =>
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
  const known = usePeople(withTrust);
  const { localUser } = useLocalUser();
  const { cloudUser } = useAuth();
  const channel = conversation?.channel ?? '';
  const addressKind = conversation?.channel_spec?.address_kind;
  const profiles = conversation?.participants;
  const addresses = conversation?.address;

  return useMemo(() => {
    if (isChannel) {
      // A conversation stamped before names were kept has only its bare addresses.
      const people = profiles?.length
        ? profiles
        : (addresses ?? []).map((address) => ({ channel, address, name: null }));
      return people.map((p) => {
        const who = { channel: p.channel, address: p.address, address_kind: addressKind };
        const { name, contact, trusted, isMe } = known({ ...who, name: p.name });
        return {
          key: `${p.channel}:${p.address}`,
          name,
          address: p.address,
          channel: p.channel,
          saved: contact,
          trusted,
          isSelf: isMe,
          contact: { kind: 'person', ...who, name },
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
      const person = member.kind === 'person' ? known(member) : null;
      const name = person?.name ?? ((m.name ?? '').trim() || personName(m));
      return {
        key: m.user_id || (typeof m.id === 'string' && m.id) || m.email || String(i),
        name,
        address: m.email ?? '',
        channel,
        userId: m.user_id ?? undefined,
        saved: person?.contact,
        // An agent, a team: added by a member, trusted through them — no trust mark of its own.
        trusted: person?.trusted ?? true,
        isSelf: !!person?.isMe,
        contact: { ...member, name },
      };
    });
  }, [isChannel, profiles, addresses, members, known, channel, addressKind, cloudUser, localUser]);
}

/** The user's trust in a person: somebody new is added to the contacts, and an account of a contact's that is not on
 *  their card yet is put there. */
export function useTrust() {
  const trust = useCallback(async (p: Participant): Promise<void> => {
    if (p.contact.kind !== 'person') return;
    if (p.saved?.holds(p.contact)) await p.saved.setTrusted(true);
    else await addPersonContact(p.contact, true);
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

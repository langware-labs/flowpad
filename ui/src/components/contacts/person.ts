import { useCallback, useDeferredValue, useMemo } from 'react';
import {
  accountKey,
  dataContext,
  isHelpdeskKind,
  personKeys,
  personOf,
  ticketSenderId,
  User,
  type Conversation,
  type FlowMessage,
  type PersonRef,
} from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { fileSenderName, personName } from '@src/components/conversation/participant-display';
import { useLocalUser } from '@src/components/conversation/useLocalUser';

export type { PersonRef };

/** Who a surface is showing, as the user knows them. */
export interface KnownPerson {
  /** What to call them: the contact's name, else the channel's name for them, else their address (`personName` for
   *  a Flowpad member). Empty for nobody. */
  name: string;
  /** The name the user knows them by; none for a stranger. */
  knownAs?: string;
  /** The user's contact for them, or the user's own row. */
  contact?: User;
  isMe: boolean;
  /** The user trusts them, on this very account. */
  trusted: boolean;
}

/** Whether this runtime keeps an address book: a hub page has none, so no card opens there. */
export const contactsAvailable = (): boolean => dataContext.caps.localFiles;

/** Whether a person's card can be opened: a contact can be found by what names them (a bare name finds nobody), and
 *  this runtime keeps contacts. The one rule every surface asks. The user's own name opens their own card. */
export const canOpenContact = (person: PersonRef | null | undefined): person is PersonRef =>
  contactsAvailable() && personKeys(person).length > 0;

const books = new WeakMap<User[], Map<string, User>>();

/** `contacts` by every key they are known by, the user's own row first; built once per list. */
function bookOf(contacts: User[]): Map<string, User> {
  let book = books.get(contacts);
  if (!book) {
    book = new Map();
    for (const contact of contacts) {
      for (const key of personKeys(contact)) {
        if (!book.has(key) || contact.isLocal) book.set(key, contact);
      }
    }
    books.set(contacts, book);
  }
  return book;
}

/** The user's contact for a person: the one who holds that very account, else the one it belongs to by who they are. */
export function findContact(contacts: User[], p: PersonRef | null | undefined): User | undefined {
  if (!p) return undefined;
  const book = bookOf(contacts);
  const exact = p.channel ? [accountKey(p.channel, p.address)] : [];
  return [...exact, ...personKeys(p)].map((key) => book.get(key)).find((found) => !!found);
}

export type PersonLookup = (person: PersonRef | null | undefined) => KnownPerson;

/** The one lookup every surface names people with. A list calls it once and hands it to each row. `enabled`: whether
 *  the contacts are read; without them people are who their channel says. */
export function usePeople(enabled = contactsAvailable()): PersonLookup {
  const { contacts } = useContacts(undefined, enabled);
  const { cloudUser } = useAuth();
  const { localUser } = useLocalUser();
  // Every key the user goes by: the account signed in, and this machine's own person with their accounts.
  const me = useMemo(() => {
    const own = contacts.find((u) => u.isLocal);
    return { own, keys: new Set([cloudUser, localUser, dataContext.bootstrapInfo?.user, own].flatMap(personKeys)) };
  }, [contacts, cloudUser, localUser]);
  const lookup = useCallback<PersonLookup>(
    (person) => {
      const isMe = personKeys(person).some((key) => me.keys.has(key));
      const contact = isMe ? me.own : findContact(contacts, person);
      const given = person?.channel ? person.name || person.address : person && personName(person);
      // The user's own row says what they are called: the name they typed, else their account's. A hub page has none.
      const knownAs = ((isMe && localUser?.name) || contact?.name || (isMe && cloudUser?.name) || '').trim() || undefined;
      return { name: knownAs || given?.trim() || '', knownAs, contact, isMe, trusted: !!person && !!contact?.trusted && contact.holds(person) };
    },
    [contacts, me, cloudUser?.name, localUser?.name],
  );
  // A sync that learns fifty people changes the contacts fifty times: the rows are redrawn when it is done.
  return useDeferredValue(lookup);
}

/** Who says what an automation wrote: it carries the id of the person it ran for, who did not write it. */
export const FLOWPAD = 'Flowpad';

/**
 * Who wrote a message of a conversation: `name` is their contact's, else what the message says. A ticket's side is
 * read as its desk, by everyone (the hub masks its names): only the one who asked is looked up there. A message opened
 * from a file is the file's, whoever it says wrote it.
 */
export function writerOf(
  known: PersonLookup,
  message: Parameters<typeof personOf>[0] & Partial<Pick<FlowMessage, 'writtenByAutomation'>>,
  conversation: Pick<Conversation, 'kind' | 'initiated_by' | 'channel_spec'> | null | undefined,
): KnownPerson {
  const file = fileSenderName(message);
  if (file) return { name: file, knownAs: file, isMe: false, trusted: false };
  const masked = isHelpdeskKind(conversation?.kind) && ticketSenderId(message) !== conversation?.initiated_by;
  const writer = known(masked ? null : personOf(message, conversation?.channel_spec?.address_kind));
  if (message.writtenByAutomation) return { ...known(null), name: FLOWPAD, knownAs: FLOWPAD };
  return { ...writer, name: writer.knownAs || message.sender_name?.trim() || writer.name };
}

/** The user adds a person to the contacts, trusted or not (the existing contact when already known). */
export function addPersonContact(p: PersonRef, trusted: boolean): Promise<User> {
  const name = p.name ?? undefined;
  return User.addContact(
    p.user_id || p.email || !p.channel
      ? { name, user_id: p.user_id ?? undefined, email: p.email ?? undefined, trusted }
      : { name, channel: p.channel, address: p.address ?? '', trusted },
  );
}

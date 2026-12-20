import { dataContext, samePerson, User, type TaskPerson } from '@sdk';
import { participantIsUser } from '@src/components/conversation/participant-display';

/** Whatever a surface knows of a person: enough of it finds their contact, and opens their card. */
export interface PersonRef {
  name?: string | null;
  /** A Flowpad member's hub id. */
  user_id?: string | null;
  email?: string | null;
  /** Somebody on an outside channel: the channel and their address on it. */
  channel?: string | null;
  address?: string | null;
}

/** Whether a person is named by something a contact can be found by (a bare name is not). */
export function hasIdentity(p: PersonRef | null | undefined): p is PersonRef {
  return !!p && !!(p.user_id || p.email || (p.channel && p.address));
}

/** Whether this runtime keeps an address book: a hub page has none, so no card opens there. */
export const contactsAvailable = (): boolean => dataContext.caps.localFiles;

/** Whether a person's card can be opened: they are named by an id, they are not the `viewer`, and this
 *  runtime keeps contacts. The one rule every surface asks. */
export function canOpenContact(person: PersonRef | null | undefined, viewer: TaskPerson | null): person is PersonRef {
  if (!contactsAvailable() || !hasIdentity(person)) return false;
  // The backend's own local user is the viewer too, under an id the cloud account does not carry.
  const localId = dataContext.bootstrapInfo?.user?.id;
  return !samePerson(person, viewer) && !(!!localId && person.user_id === localId);
}

/** The user's contact for a person: by their profile on a channel, else by hub id or email. The one join. */
export function findContact(contacts: User[], p: PersonRef | null | undefined): User | undefined {
  if (!p) return undefined;
  if (p.channel && p.address) {
    const onChannel = contacts.find((u) => u.holds(p.channel!, p.address!));
    if (onChannel) return onChannel;
  }
  if (!p.user_id && !p.email) return undefined;
  return contacts.find(
    (u) =>
      (!!p.user_id && (u.user_id === p.user_id || u.id === p.user_id)) ||
      participantIsUser({ user_id: p.user_id ?? undefined, email: p.email ?? undefined }, { email: u.email }),
  );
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

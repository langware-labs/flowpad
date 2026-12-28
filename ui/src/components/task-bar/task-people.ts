import { useMemo } from 'react';
import { type TaskPerson } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { participantFromContact } from '@src/components/contact-picker/use-contacts';
import { usePeople } from '@src/components/contacts/person';
import { personName } from '@src/components/conversation/participant-display';
import { useTaskViewer } from '@src/hooks/use-my-email';

/** A task's person with everything known about them: both identifiers when a contact has them, and a name. */
export interface NamedTaskPerson extends TaskPerson {
  name: string;
}

/**
 * Who a task's people are, for display. A task names a person by hub user id, by email, or both; the
 * name is the one the user knows them by (`usePeople`), else what the task itself carries (`personName`:
 * the email's name, else a short id).
 */
export function useTaskPeople(): {
  me: TaskPerson | null;
  person: (who: TaskPerson | null | undefined) => NamedTaskPerson | null;
  name: (who: TaskPerson | null | undefined) => string;
  /** How a list names them: their email when known, else their name. */
  label: (who: TaskPerson | null | undefined) => string;
} {
  const me = useTaskViewer();
  const known = usePeople(useAfterPrimaryContent());
  return useMemo(() => {
    const person = (who: TaskPerson | null | undefined): NamedTaskPerson | null => {
      if (!who || !(who.user_id || who.email)) return null;
      const { isMe, contact, knownAs } = known(who);
      const ids = isMe ? me : contact && participantFromContact(contact);
      const full = { user_id: who.user_id || ids?.user_id, email: who.email || ids?.email };
      return { ...full, name: personName({ ...full, name: knownAs }) };
    };
    const name = (who: TaskPerson | null | undefined) => person(who)?.name ?? '';
    return { me, person, name, label: (who) => who?.email || name(who) };
  }, [me, known]);
}

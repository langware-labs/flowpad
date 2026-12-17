import { useMemo } from 'react';
import { samePerson, type TaskPerson } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { participantFromContact, useContacts } from '@src/components/contact-picker/use-contacts';
import { personName } from '@src/components/conversation/participant-display';
import { useTaskViewer } from '@src/hooks/use-my-email';

/** A task's person with everything known about them: both identifiers when a contact has them, and a name. */
export interface NamedTaskPerson extends TaskPerson {
  name: string;
}

/**
 * Who a task's people are, for display. A task names a person by hub user id, by email, or both; the
 * name comes from me (when it is me), else from the contact that is the same person, else from what
 * the task itself carries (`personName`: the email's name, else a short id).
 */
export function useTaskPeople(): {
  me: TaskPerson | null;
  person: (who: TaskPerson | null | undefined) => NamedTaskPerson | null;
  name: (who: TaskPerson | null | undefined) => string;
  /** How a list names them: their email when known, else their name. */
  label: (who: TaskPerson | null | undefined) => string;
} {
  const me = useTaskViewer();
  const { cloudUser } = useAuth();
  const started = useAfterPrimaryContent();
  const { contacts } = useContacts(undefined, started);
  return useMemo(() => {
    const person = (who: TaskPerson | null | undefined): NamedTaskPerson | null => {
      if (!who || !(who.user_id || who.email)) return null;
      const known = samePerson(who, me)
        ? { user_id: me?.user_id, email: me?.email, name: cloudUser?.name }
        : contacts.map(participantFromContact).find((c) => samePerson(c, who));
      const full = { user_id: who.user_id || known?.user_id, email: who.email || known?.email };
      return { ...full, name: personName({ ...full, name: known?.name }) };
    };
    const name = (who: TaskPerson | null | undefined) => person(who)?.name ?? '';
    return { me, person, name, label: (who) => who?.email || name(who) };
  }, [me, cloudUser?.name, contacts]);
}

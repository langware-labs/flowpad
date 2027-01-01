import { useMemo } from 'react';
import { normalizeEmail, type TaskPerson } from '@sdk';
import { useAuth } from '@sdk/react/hooks';

/** My email, normalized: the cloud account's when signed in, else the local user's. Null when neither has one. */
export function useMyEmail(): string | null {
  const { cloudUser, currentUser } = useAuth();
  return normalizeEmail(cloudUser?.email || currentUser?.email) || null;
}

/** Me as a task sees a person: my hub user id (the identity) and my email. Null when I have neither. */
export function useTaskViewer(): TaskPerson | null {
  const email = useMyEmail();
  const userId = useAuth().cloudUser?.id ?? null;
  return useMemo(() => (email || userId ? { user_id: userId, email } : null), [email, userId]);
}

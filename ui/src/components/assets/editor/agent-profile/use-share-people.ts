import { Deployment, TypeId, type ConversationParticipant } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useLingui } from '@lingui/react/macro';
import { useMemo, useState } from 'react';

import { useMembers } from '@src/hooks/use-members';
import { errorMessage } from '@src/lib/error-message';
import { pickInvitableEmails } from '@src/pages/hub-home/share-sandbox';

import { DEPLOYMENT_SHARE_ROLE, shareDeploymentByEmail } from './share-deployment';

export type SharePeopleState = ReturnType<typeof useSharePeople>;

/** The people a deployment is shared with, for the row that adds them (`SharePeople`) and the dialog's Done. */
export function useSharePeople(deployment: Deployment) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);

  const { members, removeMember, refresh } = useMembers(
    useMemo(() => new TypeId(Deployment.type, deployment.id), [deployment.id]),
  );
  // The roster also names people who only see the deployment through its project: they cannot talk to it.
  const sharedWith = members.filter(
    (m) =>
      m.user_id &&
      m.user_id !== currentUser?.id &&
      m.roles?.includes(DEPLOYMENT_SHARE_ROLE) &&
      !m.roles.includes('owner'),
  );

  /** One change at a time; a refusal is said here, in the dialog it happened in. True when it went through. */
  const act = async (run: () => Promise<boolean>, failure: string): Promise<boolean> => {
    setBusy(true);
    setProblems([]);
    try {
      return await run();
    } catch (e) {
      setProblems([errorMessage(e, failure)]);
      return false;
    } finally {
      setBusy(false);
    }
  };

  /** Invite whoever is picked. True when every one of them is in. */
  const add = async (): Promise<boolean> => {
    const emails = pickInvitableEmails(selected, [], currentUser?.email);
    if (emails.length === 0) {
      setProblems([t`Add someone to share with.`]);
      return false;
    }
    return act(
      async () => {
        // Always resolves — failures are reported per address, and stay picked to be corrected or tried again.
        const { granted, failed } = await shareDeploymentByEmail(deployment, emails);
        setProblems(failed.map((f) => `${f.email} — ${f.reason}`));
        setSelected(selected.filter((p) => !granted.includes((p.email ?? '').toLowerCase())));
        if (granted.length > 0) await refresh();
        return failed.length === 0;
      },
      t`Could not share`,
    );
  };

  const remove = (userId: string) =>
    act(
      async () => {
        await removeMember(userId);
        return true;
      },
      t`Could not remove`,
    );

  /** Done: whoever is picked and not added yet is invited first, never dropped without a word. */
  const finish = async (close: () => void) => {
    if (selected.length === 0 || (await add())) close();
  };

  return {
    selected,
    setSelected,
    excludeUserId: currentUser?.id ?? undefined,
    busy,
    problems,
    sharedWith,
    add,
    remove,
    finish,
  };
}

import { AgentMode, Deployment, getMembers, TypeId, type ConversationParticipant, type Participant } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useLingui } from '@lingui/react/macro';
import { useMemo, useState } from 'react';

import { useMembers } from '@src/hooks/use-members';
import { errorDetail, errorMessage, errorStatus } from '@src/lib/error-message';
import { pickInvitableEmails } from '@src/pages/hub-home/share-sandbox';

import { DEPLOYMENT_SHARE_ROLE, isAlreadyMember, shareDeploymentByEmail } from './share-deployment';

export type SharePeopleState = ReturnType<typeof useSharePeople>;

/** Who of a deployment's roster it was shared with by name. The roster also names people who only see the deployment
 *  through its project: they cannot talk to it. */
const addedByName = (roster: Participant[], currentUserId?: string) =>
  roster.filter(
    (m) =>
      m.user_id &&
      m.user_id !== currentUserId &&
      m.roles?.includes(DEPLOYMENT_SHARE_ROLE) &&
      !m.roles.includes('owner'),
  );

/** The names of the people a deployment was shared with by name, or null when they could not be read. */
export async function namedPeople(deploymentId: string, currentUserId?: string): Promise<string[] | null> {
  const roster = await getMembers(new TypeId(Deployment.type, deploymentId)).catch(() => null);
  return roster && addedByName(roster, currentUserId).map((m) => m.name || m.email || '');
}

/** The people a deployment was shared with by name, and the change of its roster. */
export function useSharedWith(deploymentId: string) {
  const { currentUser } = useAuth();
  const { members, removeMember, refresh } = useMembers(
    useMemo(() => new TypeId(Deployment.type, deploymentId), [deploymentId]),
  );
  return { sharedWith: addedByName(members, currentUser?.id), removeMember, refresh };
}

/** The people a deployment is shared with, for the row that adds them (`SharePeople`) and the dialog's Done. */
export function useSharePeople(deployment: Deployment) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const { sharedWith, removeMember, refresh } = useSharedWith(deployment.id);

  /** Why one address was not added. */
  const refusal = (error: unknown): string => {
    const status = errorStatus(error);
    if (status === 401) return t`Sign in to share this agent`;
    if (status >= 500) return t`The invitation was not sent. Try again.`;
    if (isAlreadyMember(error)) return t`They were added before, and could not be given access again.`;
    return errorDetail(error) || (status === 403 ? t`Only its owner can share it` : t`Could not share`);
  };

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
        setProblems(failed.map((f) => `${f.email} — ${refusal(f.error)}`));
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
    /** Each person has a machine of their own, which goes with them. */
    ownMachines: deployment.agent_mode === AgentMode.Private,
    add,
    remove,
    finish,
  };
}

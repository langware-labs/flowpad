/**
 * The people a deployment is shared with: add them by name or email, see who is in, take someone out. Both share
 * dialogs render it; what a person gets (the one machine, or one of their own) is the deployment's mode. The invite
 * logic is in `share-deployment.ts`.
 */
import { Deployment, TypeId, type ConversationParticipant } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { Button } from '@src/components/ui/button';
import { useMembers } from '@src/hooks/use-members';
import { errorMessage } from '@src/lib/error-message';
import { pickInvitableEmails } from '@src/pages/hub-home/share-sandbox';

import { DEPLOYMENT_SHARE_ROLE, shareDeploymentByEmail } from './share-deployment';

export function SharePeople({
  deployment,
  onPicking,
}: {
  deployment: Deployment;
  /** Someone is picked and not added yet: closing now would drop them without a word. */
  onPicking?: (picking: boolean) => void;
}) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const picking = selected.length > 0;
  useEffect(() => onPicking?.(picking), [onPicking, picking]);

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

  /** One change at a time; a refusal is said here, in the dialog it happened in. */
  const act = async (run: () => Promise<void>, failure: string) => {
    setBusy(true);
    setProblems([]);
    try {
      await run();
    } catch (e) {
      setProblems([errorMessage(e, failure)]);
    } finally {
      setBusy(false);
    }
  };

  const add = () => {
    const emails = pickInvitableEmails(selected, [], currentUser?.email);
    if (emails.length === 0) return setProblems([t`Add someone to share with.`]);
    void act(
      async () => {
        // Always resolves — failures are reported per address, and stay picked to be corrected or tried again.
        const { granted, failed } = await shareDeploymentByEmail(deployment, emails);
        setProblems(failed.map((f) => `${f.email} — ${f.reason}`));
        setSelected(selected.filter((p) => !granted.includes((p.email ?? '').toLowerCase())));
        if (granted.length > 0) await refresh();
      },
      t`Could not share`,
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <ContactPicker
            value={selected}
            onChange={setSelected}
            excludeUserId={currentUser?.id ?? undefined}
            disabled={busy}
            includeGroups={false}
            placeholder={t`Add people by name or email…`}
            testId="share-people-input"
          />
        </div>
        <AddressBookButton value={selected} onChange={setSelected} excludeUserId={currentUser?.id ?? undefined} />
        <Button variant="outline" className="text-xs" onClick={add} disabled={busy} data-testid="share-people-submit">
          <Trans>Add</Trans>
        </Button>
      </div>

      {sharedWith.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm" data-testid="share-people-members">
          {sharedWith.map((m) => (
            <li key={m.user_id} className="flex items-center justify-between gap-2">
              <span className="truncate" title={m.email ?? undefined}>
                {m.name || m.email}
              </span>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8 shrink-0 text-muted-foreground"
                disabled={busy}
                onClick={() => void act(() => removeMember(m.user_id!), t`Could not remove`)}
                aria-label={t`Remove ${m.name || m.email || ''}`}
                data-testid={`share-people-remove-${m.user_id}`}
              >
                <X className="h-4 w-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}

      {problems.length > 0 && (
        <ul className="flex flex-col gap-0.5 text-xs text-destructive" role="alert">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

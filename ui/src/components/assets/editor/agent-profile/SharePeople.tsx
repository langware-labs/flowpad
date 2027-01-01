/**
 * The people a deployment is shared with: add them by name or email, see who is in, take someone out. What a person gets
 * (the one machine, or one of their own) is the deployment's mode. The state is `useSharePeople`, the invite logic
 * `share-deployment.ts`.
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, X } from 'lucide-react';
import { useState } from 'react';

import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';

import type { SharePeopleState } from './use-share-people';

export function SharePeople({
  people,
  canAdd = true,
}: {
  people: SharePeopleState;
  /** Off where nobody new is let in: whoever is in is only taken out. */
  canAdd?: boolean;
}) {
  const { t } = useLingui();
  const { selected, setSelected, excludeUserId, busy, problems, sharedWith, ownMachines, add, remove } = people;
  const [removing, setRemoving] = useState<(typeof sharedWith)[number] | null>(null);

  return (
    <div className="flex flex-col gap-4">
      {canAdd && (
        <ContactPicker
          value={selected}
          onChange={setSelected}
          excludeUserId={excludeUserId}
          disabled={busy}
          includeGroups={false}
          placeholder={t`Add people by name or email…`}
          testId="share-people-input"
          trailing={
            <>
              <AddressBookButton value={selected} onChange={setSelected} excludeUserId={excludeUserId} />
              <Button
                variant="outline"
                className="text-xs"
                onClick={() => void add()}
                disabled={busy}
                data-testid="share-people-submit"
              >
                <Trans>Add</Trans>
              </Button>
            </>
          }
        />
      )}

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
                onClick={() => (ownMachines ? setRemoving(m) : void remove(m.user_id!))}
                aria-label={t`Remove ${m.name || m.email || ''}`}
                data-testid={`share-people-remove-${m.user_id}`}
              >
                <X className="h-4 w-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={t`Remove ${removing?.name || removing?.email || ''}?`}
        description={t`Their machine is deleted, with everything on it. This cannot be undone.`}
        confirmLabel={t`Remove`}
        cancelLabel={t`Cancel`}
        variant="destructive"
        onConfirm={() => void remove(removing!.user_id!)}
        testId="share-people-remove-confirm"
      />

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

/** Closes the share dialog, inviting whoever is still picked. A refused address keeps it open, to be corrected. */
export function SharePeopleDone({ people, onClose }: { people: SharePeopleState; onClose: () => void }) {
  return (
    <Button
      size="sm"
      disabled={people.busy}
      onClick={() => void people.finish(onClose)}
      data-testid="share-people-done"
    >
      {people.busy && <Loader2 className="h-4 w-4 animate-spin" />}
      <Trans>Done</Trans>
    </Button>
  );
}

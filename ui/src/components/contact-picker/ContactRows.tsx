import type { ReactNode } from 'react';
import { BookUser, IdCard } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { User } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { DialogTitle } from '@src/components/ui/dialog';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import { TrustedCheck } from '@src/components/conversation/trust-marks';
import { AddProfileRow } from './AddProfileRow';
import { participantFromContact, participantKey } from './use-contacts';
import { personName } from '@src/components/conversation/participant-display';

/** The Contacts dialog title, with "+ Add contact": the only way a person gets into the address book. */
export function ContactsTitle({ onAdd, testId, title }: { onAdd?: () => void; testId: string; title?: ReactNode }) {
  return (
    <DialogTitle className="flex items-center justify-between gap-2 pe-6">
      <span className="flex items-center gap-2">
        <BookUser className="h-4 w-4 text-primary" />
        {title ?? <Trans>Contacts</Trans>}
      </span>
      {onAdd && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 rounded-md px-2 text-xs"
          onClick={onAdd}
          data-testid={`${testId}-add`}
        >
          <Trans>+ Add contact</Trans>
        </Button>
      )}
    </DialogTitle>
  );
}

/** The bordered, scrolling list both address-book lists sit in. `first` is a row above the list (an add form). */
export function ContactListBox({
  empty,
  first,
  children,
}: {
  empty: ReactNode;
  first?: ReactNode;
  children: ReactNode[];
}) {
  return (
    <div className="max-h-72 overflow-y-auto rounded-md border border-border">
      {first}
      {children.length === 0 ? (
        <p className="px-3 py-4 text-center text-xs text-muted-foreground">{empty}</p>
      ) : (
        children
      )}
    </div>
  );
}

interface ContactRowsProps {
  contacts: User[];
  testId: string;
  /** Opens the contact's details. */
  onOpen: (u: User) => void;
  /** Given: each row gets a checkbox (the picker). Left out: rows only open (the manager). */
  selection?: { keys: Set<string>; onToggle: (u: User) => void };
  /** Given while "+ Add contact" is open: closes its inline row. */
  onAddClose?: () => void;
  /** Chips after a contact's address: the projects it is attached to. */
  chips?: (u: User) => ReactNode;
  /** Headed groups of the list: `title` is drawn above the row at `from`, after `lead` (rows of its own). */
  groups?: { title: ReactNode; from: number; lead?: ReactNode }[];
}

/** The address book's person list — shared by the picker and the Contacts manager. */
export function ContactRows({ contacts, testId, onOpen, selection, onAddClose, chips, groups = [] }: ContactRowsProps) {
  const { t } = useLingui();
  const { attributionForChannel } = useChannelAttribution();
  return (
    <ContactListBox
      empty={<Trans>No contacts found.</Trans>}
      first={
        onAddClose && (
          <AddProfileRow
            withName
            testId={`${testId}-add-row`}
            onCancel={onAddClose}
            onSave={async (draft) => {
              await User.addContact(draft.channel ? draft : { name: draft.name, email: draft.address });
              onAddClose();
            }}
          />
        )
      }
    >
      {[...contacts, null].flatMap((u, i) => {
        const heads = groups
          .filter((g) => g.from === i)
          .flatMap((g, n) => [
            g.lead,
            u && (
              <div
                key={`group-${i}-${n}`}
                className="px-3 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground"
              >
                {g.title}
              </div>
            ),
          ])
          .filter(Boolean);
        if (!u) return heads;
        // Rule 1: a contact known only by hub user_id (no email) still
        // belongs in the book — flag it so it reads as intentional.
        const idOnly = !u.email && !!u.user_id;
        return [
          ...heads,
          <div
            key={u.id}
            className="flex items-center gap-2 px-3 py-2 text-sm hover:bg-muted"
            data-testid={`${testId}-row-${u.id}`}
          >
            {selection && (
              <Checkbox
                checked={selection.keys.has(participantKey(participantFromContact(u)))}
                onCheckedChange={() => selection.onToggle(u)}
              />
            )}
            <button
              type="button"
              onClick={() => onOpen(u)}
              className="flex min-w-0 flex-1 items-center gap-2 text-start"
              title={t`View contact details`}
              data-testid={`${testId}-open-${u.id}`}
            >
              {!u.email && u.profiles[0] && (
                <SourceChip
                  attribution={attributionForChannel(u.profiles[0].channel)}
                  iconOnly
                />
              )}
              <span className="flex-1 truncate">{personName(u)}</span>
              {idOnly && (
                <IdCard className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-label={t`Known by user id only`} />
              )}
              {u.name && u.email && <span className="truncate text-xs text-muted-foreground">{u.email}</span>}
              {!u.email && u.profiles[0] && (
                <span className="truncate text-xs text-muted-foreground">{u.profiles[0].address}</span>
              )}
              {chips?.(u)}
              {u.trusted && <TrustedCheck />}
            </button>
          </div>
        ];
      })}
    </ContactListBox>
  );
}

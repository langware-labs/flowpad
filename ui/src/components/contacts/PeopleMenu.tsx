import { useState, type ReactNode } from 'react';
import { Trans } from '@lingui/react/macro';
import type { Conversation, TypeId } from '@sdk';
import { initialsFromLabel } from '@src/components/conversation/participant-display';
import { Avatar, AvatarFallback } from '@src/components/ui/avatar';
import { TrustedCheck } from '@src/components/conversation/trust-marks';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { isPerson, readableAddress, useParticipants } from '@src/hooks/use-participants';
import { contactsAvailable, type PersonRef } from './person';
import { cn } from '@src/lib/utils';
import { PersonCard } from './ContactName';

/** The people of a conversation, read only while the menu is open: a closed row costs nothing. */
function PeopleItems({
  conversation,
  typeId,
  onPick,
}: {
  conversation: Conversation;
  typeId: TypeId | null;
  onPick: (person: PersonRef) => void;
}) {
  // The others first, the viewer last: the order the label names them in.
  // People only: an agent or a team in the conversation has a page, not a contact card.
  const everyone = useParticipants(conversation, typeId).filter(isPerson);
  const people = [...everyone.filter((p) => !p.isSelf), ...everyone.filter((p) => p.isSelf)];
  if (!people.length) {
    return (
      <p className="px-2 py-1.5 text-xs text-muted-foreground">
        <Trans>No members</Trans>
      </p>
    );
  }
  return (
    <>
      {people.map((p) => (
        <DropdownMenuItem
          key={p.key}
          disabled={p.isSelf}
          className="gap-2"
          data-testid="people-menu-item"
          onSelect={() => p.contact.kind === 'person' && onPick(p.contact)}
        >
          <Avatar className="size-6">
            <AvatarFallback className="bg-muted text-[10px] font-bold text-muted-foreground">
              {initialsFromLabel(p.name)}
            </AvatarFallback>
          </Avatar>
          <span className="min-w-0 flex-1">
            <span className="block truncate font-medium text-foreground">{p.name}</span>
            {readableAddress(p) && (
              <span className="block truncate text-[11px] text-muted-foreground">{p.address}</span>
            )}
          </span>
          {p.isSelf ? (
            <span className="text-[10px] text-muted-foreground">
              <Trans>you</Trans>
            </span>
          ) : (
            p.trusted && <TrustedCheck />
          )}
        </DropdownMenuItem>
      ))}
    </>
  );
}

/**
 * Several people drawn as one label ("Gadi Tunes, Eran Shlomo"): the label opens the list of them, and
 * an entry opens that person's contact card.
 */
export function PeopleMenu({
  conversation,
  typeId,
  children,
  className,
}: {
  conversation: Conversation;
  typeId: TypeId | null;
  /** The label that opens the menu. */
  children: ReactNode;
  className?: string;
}) {
  const [person, setPerson] = useState<PersonRef | null>(null);
  // A runtime with no address book (a hub page) has no card to open.
  if (!contactsAvailable()) return <span className={cn('min-w-0 truncate', className)}>{children}</span>;
  return (
    <span className="contents" onClick={(e) => e.stopPropagation()}>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            className={cn('min-w-0 truncate text-start hover:underline', className)}
            data-testid="people-menu-trigger"
          >
            {children}
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-64" data-testid="people-menu">
          <PeopleItems conversation={conversation} typeId={typeId} onPick={setPerson} />
        </DropdownMenuContent>
      </DropdownMenu>
      {person && <PersonCard person={person} onClose={() => setPerson(null)} />}
    </span>
  );
}

import { useState, type ReactNode } from 'react';
import { Trans } from '@lingui/react/macro';
import { Contact } from 'lucide-react';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { personName } from '@src/components/conversation/participant-display';
import { useTaskViewer } from '@src/hooks/use-my-email';
import { cn } from '@src/lib/utils';
import { canOpenContact, type PersonRef } from './person';

/** A person's card, opened from inside a clickable row: clicks in the card do not reach the row. */
export function PersonCard({ person, onClose }: { person: PersonRef; onClose: () => void }) {
  return (
    <span className="contents" onClick={(e) => e.stopPropagation()}>
      <ContactDialog open onClose={onClose} person={person} />
    </span>
  );
}

/**
 * A person's contact card for one surface: whether there is one to open ({@link canOpenContact}), the
 * way to open it, and the card to render. Every name and every "Open contact" goes through here.
 */
export function useContactCard(person: PersonRef | null | undefined): {
  canOpen: boolean;
  open: () => void;
  card: ReactNode;
} {
  const [shown, setShown] = useState(false);
  const viewer = useTaskViewer();
  const canOpen = canOpenContact(person, viewer);
  return {
    canOpen,
    open: () => setShown(true),
    card: shown && canOpen && person ? <PersonCard person={person} onClose={() => setShown(false)} /> : null,
  };
}

/**
 * A person's name, wherever one is drawn: it opens their contact card. Plain text when there is no
 * card to open: nobody, a bare name, the viewer, a runtime with no address book.
 */
export function PersonName({
  person,
  children,
  className,
  title,
  testId = 'person-name',
}: {
  person: PersonRef | null | undefined;
  /** What to draw; the person's name when absent. */
  children?: ReactNode;
  className?: string;
  title?: string;
  testId?: string;
}) {
  const { canOpen, open, card } = useContactCard(person);
  const label = children ?? personName(person);
  if (!canOpen) {
    return (
      <span className={className} title={title}>
        {label}
      </span>
    );
  }
  return (
    <>
      <button
        type="button"
        title={title}
        className={cn('min-w-0 truncate text-start hover:underline', className)}
        data-testid={testId}
        onClick={(e) => {
          // The name sits in rows that open on a click: this click is for the person.
          e.stopPropagation();
          open();
        }}
      >
        {label}
      </button>
      {card}
    </>
  );
}

/** "Open contact", for a menu whose own click does something else (reassign): the way to the person's card. */
export function OpenContactButton({ person, className }: { person: PersonRef | null | undefined; className?: string }) {
  const { canOpen, open, card } = useContactCard(person);
  if (!canOpen) return null;
  return (
    <>
      <button
        type="button"
        className={cn(
          'flex items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm text-muted-foreground hover:bg-muted hover:text-foreground',
          className,
        )}
        data-testid="open-contact"
        onClick={open}
      >
        <Contact className="size-3.5 shrink-0" aria-hidden />
        <span className="min-w-0 truncate">
          <Trans>Open contact</Trans>
        </span>
      </button>
      {card}
    </>
  );
}

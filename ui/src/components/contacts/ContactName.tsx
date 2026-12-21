import { useMemo, useState, type ReactNode } from 'react';
import { Trans } from '@lingui/react/macro';
import { Contact } from 'lucide-react';
import {
  ContactsGroup,
  TypeId,
  type AgentContact,
  type AnyEntity,
  type ContactRef,
  type OrganizationContact,
  type TeamContact,
  Deployment,
} from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { ContactsGroupDialog } from '@src/components/contact-picker/ContactsGroupDialog';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { personName } from '@src/components/conversation/participant-display';
import { useOrgRoute } from '@src/components/organization/tabs/org-route';
import { RoomDialog } from '@src/components/stakeholders/StakeholderProjects';
import { useTaskViewer } from '@src/hooks/use-my-email';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { canOpenContact, contactsAvailable, type PersonRef } from './person';

/** What a surface holds of a contact: a ``ContactRef``, or a bare person (``PersonRef``, no ``kind``). */
export type ContactLike = ContactRef | PersonRef;

/** A bare ``PersonRef`` is a person; a ``ContactRef`` is itself. The one place the two meet. */
export function asContact(c: ContactLike | null | undefined): ContactRef | null {
  if (!c) return null;
  return 'kind' in c && typeof c.kind === 'string' ? (c) : { kind: 'person', ...(c) };
}

/** A card opened from inside a clickable row: clicks in the card do not reach the row. */
function Contained({ children }: { children: ReactNode }) {
  return (
    <span className="contents" onClick={(e) => e.stopPropagation()}>
      {children}
    </span>
  );
}

/** A person's card, for a surface that opens it on its own (a message sender, a menu row). */
export function PersonCard({ person, onClose }: { person: PersonRef; onClose: () => void }) {
  return (
    <Contained>
      <ContactDialog open onClose={onClose} person={person} />
    </Contained>
  );
}

/** A local group's card: the group, read when it opens. */
function GroupCard({ id, onClose }: { id: string; onClose: () => void }) {
  const typeId = useMemo(() => new TypeId(ContactsGroup.type, id), [id]);
  const { data: group } = useEntity<ContactsGroup>(typeId);
  if (!group) return null;
  return (
    <Contained>
      <ContactsGroupDialog open group={group} onOpenChange={(o) => !o && onClose()} />
    </Contained>
  );
}

/** The entity an agent contact acts for (``agent-<id>`` / ``deployment-<id>``): what its name opens. */
function subjectTypeId(subject: string | null | undefined): TypeId | null {
  if (!subject) return null;
  try {
    return new TypeId(subject);
  } catch {
    return null;
  }
}

interface Opener {
  canOpen: boolean;
  open: () => void;
  card: ReactNode;
}

const NOTHING: Opener = { canOpen: false, open: () => undefined, card: null };

/**
 * A contact's card on this surface, for the kinds that open a card here: a person their contact card, a room
 * its room card, a local group its group card. An agent, a team or an organization opens a page instead
 * ({@link usePageOpener}); for those this answers nothing.
 */
export function useContactCard(contactLike: ContactLike | null | undefined): Opener {
  const contact = asContact(contactLike);
  const [shown, setShown] = useState(false);
  const viewer = useTaskViewer();
  const close = () => setShown(false);
  const open = () => setShown(true);

  switch (contact?.kind) {
    case 'person': {
      const canOpen = canOpenContact(contact, viewer);
      return { canOpen, open, card: shown && canOpen ? <PersonCard person={contact} onClose={close} /> : null };
    }
    case 'room':
      return {
        canOpen: contactsAvailable(),
        open,
        card: shown ? (
          <Contained>
            <RoomDialog room={contact} onClose={close} />
          </Contained>
        ) : null,
      };
    case 'group':
      return {
        canOpen: contactsAvailable(),
        open,
        card: shown ? <GroupCard id={contact.id} onClose={close} /> : null,
      };
    default:
      return NOTHING;
  }
}

/** An agent's page: the agent, or the deployment it runs on, read from what it acts for. */
function useAgentOpener(contact: AgentContact): Opener {
  const { navigation } = useDockNavigation();
  const subject = useMemo(() => subjectTypeId(contact.subject), [contact.subject]);
  const { data: subjectEntity } = useEntity<AnyEntity>(subject);
  // A deployment acts for its main agent: the name opens that agent, the deployment only when it has none.
  const agentOf = useMemo(
    () => (subjectEntity instanceof Deployment ? subjectTypeId(subjectEntity.main_agent_id ?? undefined) : null),
    [subjectEntity],
  );
  const { data: agent } = useEntity<AnyEntity>(agentOf);
  const pointer = agent?.dockPointer ?? (agentOf ? null : subjectEntity?.dockPointer) ?? null;
  return { canOpen: !!pointer, open: () => pointer && navigation.openDock(pointer), card: null };
}

/** A team's or an organization's page. */
function useGroupPageOpener(contact: TeamContact | OrganizationContact): Opener {
  const { openTeam, setOrg } = useOrgRoute();
  const open = contact.kind === 'team' ? () => openTeam(contact.id) : () => setOrg(contact.id);
  return { canOpen: !!contact.id, open, card: null };
}

/** The name as a button when there is something to open, else plain text. */
function NameButton({
  opener,
  label,
  className,
  title,
  testId,
}: {
  opener: Opener;
  label: ReactNode;
  className?: string;
  title?: string;
  testId: string;
}) {
  if (!opener.canOpen) {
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
          // The name sits in rows that open on a click: this click is for the contact.
          e.stopPropagation();
          opener.open();
        }}
      >
        {label}
      </button>
      {opener.card}
    </>
  );
}

function CardName(props: NameProps & { contact: ContactRef | null }) {
  return <NameButton opener={useContactCard(props.contact)} {...props} />;
}

type NameProps = { label: ReactNode; className?: string; title?: string; testId: string };

function AgentName(props: NameProps & { contact: AgentContact }) {
  return <NameButton opener={useAgentOpener(props.contact)} {...props} />;
}

function GroupPageName(props: NameProps & { contact: TeamContact | OrganizationContact }) {
  return <NameButton opener={useGroupPageOpener(props.contact)} {...props} />;
}

/**
 * A contact's name, wherever one is drawn: it opens what the contact is ({@link useContactCard}). Plain text
 * when there is nothing to open: nobody, a bare name, the viewer, a runtime with no address book.
 */
export function ContactName({
  contact,
  children,
  className,
  title,
  testId = 'person-name',
}: {
  contact: ContactLike | null | undefined;
  /** What to draw; the contact's name when absent. */
  children?: ReactNode;
  className?: string;
  title?: string;
  testId?: string;
}) {
  const ref = asContact(contact);
  const label = children ?? personName(ref);
  const props = { label, className, title, testId };
  // Only the kinds that open a page use the router: a person's name renders anywhere.
  if (ref?.kind === 'agent') return <AgentName contact={ref} {...props} />;
  if (ref?.kind === 'team' || ref?.kind === 'organization') return <GroupPageName contact={ref} {...props} />;
  return <CardName contact={ref} {...props} />;
}

/** "Open contact", for a menu whose own click does something else (reassign): the way to the contact's card. */
export function OpenContactButton({ person, className }: { person: ContactLike | null | undefined; className?: string }) {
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

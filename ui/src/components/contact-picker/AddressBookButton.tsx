import { useMemo, useState } from 'react';
import { BookUser } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { normalizeEmail, type ConversationParticipant, type IChatRoom, type User, participantKey } from '@sdk';
import { RoomRow } from '@src/components/stakeholders/rows';
import { filterRooms, useAddressBook, useStakeholderProjects } from '@src/components/stakeholders/use-stakeholders';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { Dialog, DialogContent, DialogFooter, DialogHeader } from '@src/components/ui/dialog';
import { ContactRows, ContactsTitle } from './ContactRows';
import { contactsOn, filterContacts, participantOn, useContacts, type ContactChannel } from './use-contacts';

interface AddressBookButtonProps {
  /** Currently selected contacts (shared with the sibling ContactPicker). */
  value: ConversationParticipant[];
  onChange: (next: ConversationParticipant[]) => void;
  /** Hide this user id (typically the local user) from the list. */
  excludeUserId?: string | null;
  /** Gate the underlying User query (mirrors ContactPicker's `enabled`). */
  enabled?: boolean;
  disabled?: boolean;
  testId?: string;
  /** The project the pick is for: its members and stakeholders are listed first. */
  projectId?: string | null;
  /** Given: the rooms that have no conversation yet are offered too, and picking one calls this. */
  onPickRoom?: (room: IChatRoom) => void;
  /** The channel the message goes out on (as ContactPicker's `on`): only the people and rooms it reaches are
   *  listed. */
  on?: ContactChannel | null;
  /** Cap on how many can be picked (as ContactPicker's `max`): at the cap, a pick takes the place of the oldest. */
  max?: number;
}

/**
 * Generic address-book affordance: an icon button that opens a modal with a
 * checkbox multi-select of all known contacts. Selections write into the SAME
 * `value` array a ContactPicker manages (keyed by `participantKey`), so it can
 * sit next to any recipient input — share screen, NewConversationDialog, etc.
 * Reuses `useContacts` so the listed people match the typeahead exactly.
 */
export function AddressBookButton({
  value,
  onChange,
  excludeUserId,
  enabled = true,
  disabled,
  testId = 'address-book-button',
  projectId = null,
  onPickRoom,
  on,
  max,
}: AddressBookButtonProps) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  // The contact whose detail dialog is open (null = closed).
  const [detailFor, setDetailFor] = useState<User | null>(null);
  const [adding, setAdding] = useState(false);
  const { contacts: everyone } = useContacts(excludeUserId, enabled && open);
  const contacts = useMemo(() => contactsOn(everyone, on), [everyone, on]);

  // The project's own first: its members and stakeholders, as the address book answers for this project.
  const { projects } = useStakeholderProjects(enabled && open && !!projectId);
  const withRooms = !!onPickRoom && !!on; // Flowpad has no rooms to ask for
  const { entries, rooms } = useAddressBook({
    project: projectId,
    discover: withRooms,
    channel: on?.channel,
    enabled: enabled && open && (!!projectId || withRooms),
  });
  const { mine, rest, standing } = useMemo(() => {
    // One person may be several contact rows: the book names them by contact id, hub id or email.
    const known = new Map<string, 'member' | 'stakeholder'>();
    for (const e of entries) {
      if (e.kind !== 'person' || !e.project) continue;
      for (const k of [e.id, e.user_id, normalizeEmail(e.email)]) if (k) known.set(k, e.project);
    }
    const standing = (u: User) => [u.id, u.user_id, normalizeEmail(u.email)].map((k) => known.get(k ?? '')).find(Boolean) ?? null;
    const found = filterContacts(contacts, query);
    return { mine: found.filter((u) => standing(u)), rest: found.filter((u) => !standing(u)), standing };
  }, [contacts, query, entries]);
  const roomRows = filterRooms(rooms, query)
    .filter((r) => !r.conversation_id && r.channel === on?.channel)
    .map((r) => (
      <RoomRow
        key={`${r.channel}:${r.address}`}
        room={r}
        note={<Trans> · no conversation yet</Trans>}
        onClick={() => {
          onPickRoom?.(r);
          setOpen(false);
        }}
        testId={`${testId}-room`}
      />
    ));
  const headed = mine.length > 0 || roomRows.length > 0;
  const sections = [
    { title: projects.find((p) => p.id === projectId)?.displayName ?? '', contacts: mine },
    { title: headed ? <Trans>Everyone</Trans> : undefined, lead: roomRows, contacts: rest },
  ];

  const selectedKeys = useMemo(() => new Set(value.map(participantKey).filter(Boolean)), [value]);

  const keyOf = (u: User) => {
    const participant = participantOn(u, on);
    return participant ? participantKey(participant) : '';
  };
  const toggle = (u: User) => {
    const participant = participantOn(u, on);
    const key = keyOf(u);
    if (!participant || !key) return;
    if (selectedKeys.has(key)) {
      onChange(value.filter((p) => participantKey(p) !== key));
    } else {
      const next = [...value, participant];
      onChange(max ? next.slice(-max) : next);
    }
  };

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="icon"
        className="h-9 w-9 shrink-0"
        onClick={() => setOpen(true)}
        disabled={disabled}
        aria-label={t`Open address book`}
        title={t`Address book`}
        data-testid={testId}
      >
        <BookUser className="h-4 w-4" />
      </Button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-sm" data-testid={`${testId}-modal`}>
          <DialogHeader>
            <ContactsTitle onAdd={() => setAdding(true)} testId={testId} />
          </DialogHeader>

          <Input
            placeholder={t`Search by name or email`}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            data-testid={`${testId}-search`}
          />

          <ContactRows
            contacts={[]}
            sections={sections}
            testId={testId}
            onOpen={setDetailFor}
            selection={{ isPicked: (u) => selectedKeys.has(keyOf(u)), onToggle: toggle }}
            chips={(u) => {
              const what = standing(u);
              return what ? (
                <span className="shrink-0 text-xs text-muted-foreground">
                  {what === 'member' ? <Trans>member</Trans> : <Trans>stakeholder</Trans>}
                </span>
              ) : null;
            }}
            onAddClose={adding ? () => setAdding(false) : undefined}
          />

          <DialogFooter>
            <Button type="button" onClick={() => setOpen(false)}>
              <Trans>Done</Trans>
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {detailFor && <ContactDialog open onClose={() => setDetailFor(null)} user={detailFor} />}
    </>
  );
}

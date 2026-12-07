import { useMemo, useState } from 'react';
import { BookUser } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { dataContext, normalizeEmail, type ConversationParticipant, type IChatRoom, type User } from '@sdk';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import { useAddressBook, useStakeholderProjects } from '@src/components/stakeholders/use-stakeholders';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { Dialog, DialogContent, DialogFooter, DialogHeader } from '@src/components/ui/dialog';
import { ContactRows, ContactsTitle } from './ContactRows';
import { filterContacts, participantFromContact, participantKey, useContacts } from './use-contacts';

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
}: AddressBookButtonProps) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  // The contact whose detail dialog is open (null = closed).
  const [detailFor, setDetailFor] = useState<User | null>(null);
  const [adding, setAdding] = useState(false);
  const { contacts } = useContacts(excludeUserId, enabled && open);

  // The project's own first: its members and stakeholders, as the address book answers for this project.
  const local = dataContext.caps.localFiles;
  const { projects } = useStakeholderProjects(enabled && open && local && !!projectId);
  const { entries, rooms } = useAddressBook({
    project: projectId,
    discover: !!onPickRoom,
    enabled: enabled && open && local && (!!projectId || !!onPickRoom),
  });
  const { attributionForChannel } = useChannelAttribution();
  const { filtered, mine, standing } = useMemo(() => {
    // One person may be several contact rows: the book names them by contact id, hub id or email.
    const known = new Map<string, 'member' | 'stakeholder'>();
    for (const e of entries) {
      if (e.kind !== 'person' || !e.project) continue;
      for (const k of [e.id, e.user_id, normalizeEmail(e.email)]) if (k) known.set(k, e.project);
    }
    const standing = (u: User) => [u.id, u.user_id, normalizeEmail(u.email)].map((k) => known.get(k ?? '')).find(Boolean) ?? null;
    const found = filterContacts(contacts, query);
    const mine = found.filter((u) => standing(u));
    return { filtered: [...mine, ...found.filter((u) => !standing(u))], mine: mine.length, standing };
  }, [contacts, query, entries]);
  const newRooms = rooms.filter(
    (r) => !r.has_conversation && (r.name ?? r.address ?? '').toLowerCase().includes(query.trim().toLowerCase()),
  );
  const roomRows = newRooms.map((r) => {
    const attribution = attributionForChannel(r.channel!);
    const channel = attribution?.label ?? r.channel!;
    return (
      <button
        key={`${r.channel}:${r.address}`}
        type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-start text-sm hover:bg-muted"
        onClick={() => {
          onPickRoom?.({ channel: r.channel!, address: r.address!, name: r.name });
          setOpen(false);
        }}
        data-testid={`${testId}-room`}
      >
        <SourceChip attribution={attribution} iconOnly />
        <span className="flex-1 truncate">{r.name || r.address}</span>
        <span className="truncate text-xs text-muted-foreground">
          <Trans>{channel} room · no conversation yet</Trans>
        </span>
      </button>
    );
  });
  const projectName = projects.find((p) => p.id === projectId)?.displayName ?? '';
  const groups =
    mine > 0 || roomRows.length > 0
      ? [
          ...(mine > 0 ? [{ title: projectName, from: 0 }] : []),
          { title: <Trans>Everyone</Trans>, from: mine, lead: roomRows },
        ]
      : [];

  const selectedKeys = useMemo(() => new Set(value.map(participantKey).filter(Boolean)), [value]);

  const toggle = (u: User) => {
    const participant = participantFromContact(u);
    const key = participantKey(participant);
    if (!key) return;
    if (selectedKeys.has(key)) {
      onChange(value.filter((p) => participantKey(p) !== key));
    } else {
      onChange([...value, participant]);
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
            contacts={filtered}
            testId={testId}
            onOpen={setDetailFor}
            selection={{ keys: selectedKeys, onToggle: toggle }}
            groups={groups}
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

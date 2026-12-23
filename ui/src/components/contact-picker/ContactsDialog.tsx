import { useEffect, useMemo, useState } from 'react';
import { Bot, Check, LifeBuoy, Plus } from 'lucide-react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import {
  myHelpDesks,
  staffedHelpDesks,
  type ContactsGroup,
  type IChatRoom,
  type Project,
  type User,
} from '@sdk';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import { UntrustedBadge } from '@src/components/conversation/trust-marks';
import { StakeholderChip } from '@src/components/stakeholders/StakeholderMenu';
import { RoomDialog } from '@src/components/stakeholders/StakeholderProjects';
import { RoomRow } from '@src/components/stakeholders/rows';
import { filterRooms, hasStakeholders, useAddressBook, useStakeholderProjects } from '@src/components/stakeholders/use-stakeholders';
import { useAuth } from '@sdk/react/hooks';
import { ContactName } from '@src/components/contacts/ContactName';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { servedPage } from '@src/lib/hub-page-url';
import { DockPointer } from '@src/navigation/DockPointer';
import { navigateTo } from '@src/notifications';
import { ContactListBox, ContactRows, ContactsTitle } from './ContactRows';
import { ContactsGroupDialog } from './ContactsGroupDialog';
import { NewHelpDeskDialog } from './NewHelpDeskDialog';
import { filterDeployments, useDeploymentSuggestions } from './use-deployment-suggestions';
import { filterContacts, useContacts } from './use-contacts';
import { filterGroups, useContactsGroups } from './use-contacts-groups';

type Tab = 'people' | 'rooms' | 'groups' | 'agents' | 'desks';

/** A help desk in the list: one this person answers on, or one they added to ask. */
interface DeskRow {
  id: string;
  name: string;
  mine: boolean;
  on: boolean;
}

interface ContactsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Hide this user id (the local user) from People. */
  excludeUserId?: string | null;
  /** Given: the dialog picks a stakeholder for this project (rooms, then trusted people) instead of managing. */
  attachTo?: Project | null;
}

/** Contacts — the one place to see and manage everyone: people and contacts groups. */
export function ContactsDialog({ open, onOpenChange, excludeUserId, attachTo = null }: ContactsDialogProps) {
  const { t } = useLingui();
  const [tab, setTab] = useState<Tab>('people');
  const [query, setQuery] = useState('');
  const [detailFor, setDetailFor] = useState<User | null>(null);
  const [roomFor, setRoomFor] = useState<IChatRoom | null>(null);
  // Rooms and stakeholders are kept on the person's own machine: a hub page has neither.
  const local = hasStakeholders();
  const { rooms } = useAddressBook({ kind: 'room', enabled: open && (tab === 'rooms' || !!attachTo) });
  const { holding } = useStakeholderProjects(open);
  const { attributionForChannel } = useChannelAttribution();
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [openGroup, setOpenGroup] = useState<ContactsGroup | null>(null);
  const [adding, setAdding] = useState(false);
  const { contacts } = useContacts(excludeUserId, open);
  const { groups } = useContactsGroups(open);
  // The deployments this person may add to a conversation: read only while their tab shows.
  const { deployments } = useDeploymentSuggestions(open && tab === 'agents');
  const { cloudUser } = useAuth();
  const [creatingDesk, setCreatingDesk] = useState(false);
  const [desks, setDesks] = useState<DeskRow[]>([]);
  const me = cloudUser?.id ?? null;
  useEffect(() => {
    if (!open || tab !== 'desks') return;
    let current = true;
    void Promise.all([staffedHelpDesks().catch(() => []), me ? myHelpDesks(me).catch(() => []) : []]).then(
      ([staffed, added]) => {
        if (!current) return;
        const held = new Set(staffed.map((d) => d.id));
        setDesks([
          ...staffed.map((d) => ({ id: d.id, name: d.helpdesk?.display_name || d.name || '', mine: true, on: !!d.helpdesk?.enabled })),
          ...added.filter((d) => !held.has(d.id)).map((d) => ({ id: d.id, name: d.display_name, mine: false, on: d.enabled })),
        ]);
      },
    );
    return () => {
      current = false;
    };
  }, [open, tab, me]);
  const openDesk = (deskId: string) => {
    onOpenChange(false);
    // On whichever page this app serves: the hub page, or the desktop.
    navigateTo(DockPointer.forDesk(deskId).withPage(servedPage()).toUrl());
  };

  const people = useMemo(() => filterContacts(contacts, query), [contacts, query]);
  const shownRooms = useMemo(() => filterRooms(rooms, query), [rooms, query]);
  const attached = <Check className="size-3.5 shrink-0 text-emerald-500" strokeWidth={3} aria-label={t`Attached`} />;
  const shownGroups = useMemo(() => filterGroups(groups, query), [groups, query]);
  const shownDeployments = useMemo(() => filterDeployments(deployments, query), [deployments, query]);

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-md" data-testid="contacts-dialog">
          <DialogHeader>
            <ContactsTitle
              title={attachTo ? <Trans>Attach to {attachTo.displayName}</Trans> : undefined}
              onAdd={
                attachTo
                  ? undefined
                  : () => {
                      setTab('people');
                      setAdding(true);
                    }
              }
              testId="contacts"
            />
          </DialogHeader>

          {!attachTo && (
            <SegmentedControl
              options={[
                ['people', t`People`],
                ...(local ? ([['rooms', t`Rooms`]] as [Tab, string][]) : []),
                ['groups', t`Groups`],
                ['agents', t`Agents`],
                ['desks', t`Help desks`],
              ]}
              value={tab}
              onChange={(next) => {
                setTab(next);
                setQuery('');
              }}
              testId="contacts-tab"
              className="justify-self-start"
            />
          )}

          {(attachTo || tab !== 'desks') && (
            <Input
              placeholder={
                attachTo
                  ? t`Search rooms and people`
                  : tab === 'people'
                    ? t`Search by name or email`
                    : tab === 'rooms'
                      ? t`Search rooms`
                      : tab === 'agents'
                        ? t`Search agents`
                        : t`Search groups`
              }
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              data-testid="contacts-search"
            />
          )}

          {attachTo ? (
            // Pick a stakeholder: every room, then the people with a channel profile. Only a trusted person attaches.
            <ContactListBox empty={<Trans>No rooms or people to attach yet.</Trans>}>
              {[
                ...shownRooms.map((r) => {
                  const held = attachTo.holdsStakeholder('room', r.channel, r.address);
                  return (
                    <RoomRow
                      key={`${r.channel}:${r.address}`}
                      room={r}
                      onClick={() => void attachTo.setStakeholder('room', r)}
                      disabled={held}
                      testId="contacts-room-row"
                    >
                      {held ? attached : null}
                    </RoomRow>
                  );
                }),
                ...people
                  .filter((u) => u.profiles.length > 0)
                  .map((u) => {
                    const p = u.profiles[0];
                    const held = attachTo.holdsStakeholder('person', p.channel, p.address);
                    return (
                      <button
                        key={u.id}
                        type="button"
                        className="flex w-full items-center gap-2 px-3 py-2 text-start text-sm hover:bg-muted disabled:opacity-60 disabled:hover:bg-transparent"
                        disabled={held || !u.trusted}
                        title={u.trusted ? undefined : t`Trust this contact first: only a trusted contact can be attached`}
                        onClick={() => void attachTo.setStakeholder('person', { ...p, name: u.name ?? p.name })}
                        data-testid="contacts-attach-person"
                      >
                        <SourceChip attribution={attributionForChannel(p.channel)} iconOnly />
                        <span className="flex-1 truncate">{u.name || p.name || p.address}</span>
                        <span className="truncate text-xs text-muted-foreground">{p.address}</span>
                        {held ? attached : !u.trusted ? <UntrustedBadge /> : null}
                      </button>
                    );
                  }),
              ]}
            </ContactListBox>
          ) : tab === 'rooms' ? (
            <ContactListBox empty={<Trans>No rooms yet. A room appears with its first conversation.</Trans>}>
              {shownRooms.map((r) => (
                <RoomRow key={`${r.channel}:${r.address}`} room={r} onClick={() => setRoomFor(r)} testId="contacts-room-row">
                  {holding('room', [r]).map((p) => (
                    <StakeholderChip key={p.id} name={p.displayName} />
                  ))}
                </RoomRow>
              ))}
            </ContactListBox>
          ) : tab === 'desks' ? (
            <>
              <ContactListBox empty={<Trans>No help desks yet. Create your own support line, or open a desk's link to add it.</Trans>}>
                {desks.map((desk) => (
                  <button
                    key={desk.id}
                    type="button"
                    className="flex w-full items-center gap-2 px-3 py-2 text-start text-sm hover:bg-muted/40"
                    onClick={() => openDesk(desk.id)}
                    data-testid={`contacts-desk-row-${desk.id}`}
                  >
                    <LifeBuoy className="h-3.5 w-3.5 shrink-0 text-red-500" />
                    <span className="flex-1 truncate">{desk.name}</span>
                    <span className="text-xs text-muted-foreground">
                      {desk.mine ? desk.on ? <Trans>You answer · on</Trans> : <Trans>You answer · off</Trans> : <Trans>You can ask</Trans>}
                    </span>
                  </button>
                ))}
              </ContactListBox>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="w-fit justify-self-start"
                onClick={() => setCreatingDesk(true)}
                data-testid="contacts-new-desk"
              >
                <Plus className="h-3.5 w-3.5" />
                <Trans>New help desk</Trans>
              </Button>
            </>
          ) : tab === 'people' ? (
            <ContactRows
              contacts={people}
              testId="contacts"
              onOpen={setDetailFor}
              onAddClose={adding ? () => setAdding(false) : undefined}
              chips={(u) => holding('person', u.profiles).map((p) => <StakeholderChip key={p.id} name={p.displayName} />)}
            />
          ) : tab === 'agents' ? (
            <ContactListBox empty={<Trans>No agents you can add to a conversation yet.</Trans>}>
              {shownDeployments.map((deployment) => (
                <div
                  key={deployment.id}
                  className="flex items-center gap-2 px-3 py-2 text-sm"
                  data-testid={`contacts-deployment-row-${deployment.id}`}
                >
                  <Bot className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <ContactName
                    contact={{ kind: 'agent', name: deployment.name, subject: `deployment-${deployment.id}` }}
                    className="flex-1 truncate"
                    testId={`contacts-deployment-open-${deployment.id}`}
                  />
                </div>
              ))}
            </ContactListBox>
          ) : (
            <>
              <ContactListBox empty={<Trans>No groups yet.</Trans>}>
                {shownGroups.map((g) => (
                  <div
                    key={g.id}
                    className="flex items-center gap-2 px-3 py-2 text-sm"
                    data-testid={`contacts-group-row-${g.id}`}
                  >
                    {/* The list holds the group already: its card opens on it, with no second read. */}
                    <button
                      type="button"
                      className="min-w-0 flex-1 truncate text-start hover:underline"
                      onClick={() => setOpenGroup(g)}
                      data-testid={`contacts-group-open-${g.id}`}
                    >
                      {g.displayName}
                    </button>
                    <span className="text-xs text-muted-foreground">
                      <Plural value={g.contacts.length} one="# member" other="# members" />
                    </span>
                  </div>
                ))}
              </ContactListBox>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="w-fit justify-self-start"
                onClick={() => setCreatingGroup(true)}
                data-testid="contacts-new-group"
              >
                <Plus className="h-3.5 w-3.5" />
                <Trans>New group</Trans>
              </Button>
            </>
          )}

          <DialogFooter>
            <Button type="button" onClick={() => onOpenChange(false)}>
              <Trans>Done</Trans>
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ContactsGroupDialog open={creatingGroup} onOpenChange={setCreatingGroup} />
      <ContactsGroupDialog open={!!openGroup} group={openGroup} onOpenChange={(o) => !o && setOpenGroup(null)} />
      <NewHelpDeskDialog open={creatingDesk} onOpenChange={setCreatingDesk} onCreated={openDesk} />
      {detailFor && <ContactDialog open onClose={() => setDetailFor(null)} user={detailFor} />}
      {roomFor && <RoomDialog room={roomFor} onClose={() => setRoomFor(null)} />}
    </>
  );
}

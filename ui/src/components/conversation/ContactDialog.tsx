import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { MessagesSquare, User as UserIcon } from 'lucide-react';
import { ActionInfo, type User } from '@sdk';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { StakeholderProjects } from '@src/components/stakeholders/StakeholderProjects';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { Button } from '@src/components/ui/button';
import { useAction } from '@src/hooks/use-action';
import { personName } from '@src/components/conversation/participant-display';
import { Switch } from '@src/components/ui/switch';
import { addPersonContact, findContact, type PersonRef } from '@src/components/contacts/person';
import { useProfileChannels } from '@src/hooks/use-participants';
import { errorMessage } from '@src/lib/error-message';
import { UntrustedBadge } from './trust-marks';
import { AddProfileRow } from '@src/components/contact-picker/AddProfileRow';
import { SourceChip, channelLabel, useChannelAttribution } from './channel-attribution';

/** Flowpad's own chat, as a channel name (`HOME_CHANNEL` in flow_sdk/builtin/conversation_channel.py). */
const HOME_CHANNEL = 'flowpad';
/** A contact known by an email alone: the channel family any mail source speaks. */
const EMAIL_CHANNEL = 'email';

/** A profile a match linked in the last day: the card marks it "New". */
const NEW_FOR_MS = 24 * 60 * 60 * 1000;
function isNewlyLinked(at: string | undefined): boolean {
  return !!at && Date.now() - new Date(at).getTime() < NEW_FOR_MS;
}

/** Details tab: who the contact is, the user's trust in them, and the ways to reach them. */
function ContactDetails({ user }: { user: User }) {
  const { t } = useLingui();
  const { attributionFor } = useChannelAttribution();
  const [adding, setAdding] = useState(false);
  const canAddProfile = useProfileChannels().length > 0;
  // Stakeholders are kept on the person's own machine: a hub page has none to show.
  // The actions answer the fresh row into `user`; this re-renders the card on it.
  const [, redraw] = useState(0);
  const act = (work: Promise<void>) => work.then(() => redraw((n) => n + 1));
  // Their Flowpad identity (or bare email) is a profile too, listed first.
  const profiles = [
    ...(user.email && (user.user_id || !user.profiles.length)
      ? [{ channel: user.user_id ? HOME_CHANNEL : EMAIL_CHANNEL, address: user.email }]
      : []),
    ...user.profiles,
  ];
  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="contact-details-tab">
      <div className="flex items-center gap-3">
        {user.picture ? (
          <img src={user.picture} alt="" referrerPolicy="no-referrer" className="h-10 w-10 rounded-full object-cover" />
        ) : (
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
            <UserIcon className="h-5 w-5" />
          </span>
        )}
        <div className="min-w-0">
          <div className="truncate font-medium">{personName(user)}</div>
          {user.email && <div className="truncate text-xs text-muted-foreground">{user.email}</div>}
        </div>
        <span className="ms-auto flex flex-col items-end gap-0.5">
          <label className="flex items-center gap-2 text-xs font-medium">
            <Trans>Trusted</Trans>
            <Switch
              checked={user.trusted}
              onCheckedChange={(v) => void act(user.setTrusted(v))}
              aria-label={t`Trusted`}
              data-testid="contact-trusted"
            />
          </label>
          <label className="flex items-center gap-2 text-xs font-medium">
            <Trans>Blocked</Trans>
            <Switch
              checked={user.blocked}
              onCheckedChange={(v) => void act(user.setBlocked(v))}
              aria-label={t`Blocked`}
              data-testid="contact-blocked-switch"
            />
          </label>
          {!user.trusted && (
            <span className="text-[10px] font-semibold text-yellow-400" data-testid="contact-blocked">
              <Trans>automations are blocked</Trans>
            </span>
          )}
        </span>
      </div>
      <div className="flex flex-col divide-y rounded-md border" data-testid="contact-profiles">
        {profiles.map((p) => {
          const attribution = attributionFor({ kind: p.channel, namespace: '', key: '', url: null });
          return (
            <div key={`${p.channel}:${p.address}`} className="flex items-center gap-3 px-3 py-2 text-sm">
              <SourceChip attribution={attribution} iconOnly />
              <span className="font-medium">{attribution?.label || channelLabel(p.channel)}</span>
              {isNewlyLinked(user.linked_at?.[`${p.channel}:${p.address}`]) && (
                <span
                  className="rounded-full bg-emerald-500/15 px-1.5 text-[10px] font-semibold text-emerald-500"
                  data-testid="contact-profile-new"
                >
                  <Trans>New</Trans>
                </span>
              )}
              <span className="ms-auto truncate font-mono text-xs text-muted-foreground">{p.address}</span>
            </div>
          );
        })}
        {adding ? (
          <AddProfileRow
            testId="contact-add-profile-row"
            onCancel={() => setAdding(false)}
            onSave={async ({ channel, address }) => {
              await act(user.addProfile(channel, address));
              setAdding(false);
            }}
          />
        ) : !canAddProfile ? null : (
          <button
            type="button"
            className="px-3 py-2 text-start text-xs text-muted-foreground hover:bg-accent"
            onClick={() => setAdding(true)}
            data-testid="contact-add-profile"
          >
            <Trans>+ Add profile</Trans>
          </button>
        )}
      </div>
      <StakeholderProjects kind="person" entries={user.profiles} trusted={user.trusted} />
    </div>
  );
}

/** Conversations tab (rule 6): the contact's conversations; opening it runs the
 *  same address-book scan scoped to this contact. */
interface ScannedConversation {
  id: string;
  title?: string | null;
  updated_date?: string | null;
}

function ContactConversations({ user, active }: { user: User; active: boolean }) {
  // Rule 6: opening this tab runs the scoped scan — it BOTH upserts the contact
  // from every conversation it appears in AND returns those conversations. The
  // backend matches by email OR user_id OR local id (more robust than a purely
  // client-side participant-key match), so the returned list is authoritative.
  const scanInfo = useMemo(() => (user.id ? new ActionInfo('conversations', 'user', user.id, 'GET') : null), [user.id]);
  const { data, loading } = useAction<ScannedConversation[]>(scanInfo, { enabled: active });
  const conversations = data ?? [];

  if (loading && conversations.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        <Trans>Loading…</Trans>
      </p>
    );
  }
  if (conversations.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        <Trans>No conversations with this contact yet.</Trans>
      </p>
    );
  }
  return (
    <ul className="flex flex-col gap-1" data-testid="contact-conversations-tab">
      {conversations.map((c) => (
        <li
          key={c.id}
          className="flex items-center justify-between gap-2 rounded-md border border-border px-3 py-2 text-sm"
          data-testid={`contact-conv-${c.id}`}
        >
          <span className="min-w-0 flex-1 truncate">{c.title || 'Untitled conversation'}</span>
          <span className="shrink-0 text-xs text-muted-foreground">
            {c.updated_date ? new Date(c.updated_date).toLocaleDateString() : ''}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Somebody who is not a contact yet is an untrusted person: the card says so and offers the same two
 * verdicts their chip does. Either one adds them to the contacts; just opening the card saves nothing.
 */
function StrangerDetails({ person, onAdded }: { person: PersonRef; onAdded: (contact: User) => void }) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const address = person.email || person.address;
  const decide = (trusted: boolean) => {
    setBusy(true);
    setFailure(null);
    void addPersonContact(person, trusted)
      .then(async (contact) => {
        if (!trusted) await contact.setBlocked(true);
        onAdded(contact);
      })
      .catch((e) => setFailure(errorMessage(e, t`Could not add the contact`)))
      .finally(() => setBusy(false));
  };
  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="contact-stranger">
      <div className="flex items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
          <UserIcon className="h-5 w-5" />
        </span>
        <div className="min-w-0">
          <div className="truncate font-medium">{personName(person)}</div>
          {address && <div className="truncate text-xs text-muted-foreground">{address}</div>}
        </div>
        <UntrustedBadge className="ms-auto" />
      </div>
      <p className="text-xs text-muted-foreground">
        <Trans>Not in your contacts yet. Automations run only on trusted contacts.</Trans>
      </p>
      <div className="flex gap-2">
        <Button size="sm" disabled={busy} onClick={() => decide(true)} data-testid="contact-stranger-trust">
          <Trans>Trust</Trans>
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => decide(false)}
          data-testid="contact-stranger-block"
        >
          <Trans>Block</Trans>
        </Button>
      </div>
      {failure && <p className="text-xs text-destructive">{failure}</p>}
    </div>
  );
}

/**
 * Contact dialog: the contact's Details and Conversations. Opened on a `user` from the address book, or
 * on a `person` wherever a name is drawn — their contact when the user has one, else the untrusted card.
 */
export function ContactDialog({
  open,
  onClose,
  user,
  person,
}: {
  open: boolean;
  onClose: () => void;
  user?: User;
  person?: PersonRef;
}) {
  const { t } = useLingui();
  const [tab, setTab] = useState<'details' | 'conversations'>('details');
  const { contacts } = useContacts(undefined, !user);
  const [added, setAdded] = useState<User | null>(null);
  const contact = user ?? added ?? findContact(contacts, person);
  const who = contact?.name?.trim() || contact?.email?.trim() || (person && personName(person)) || t`this contact`;

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent className="sm:max-w-md" data-testid="contact-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <UserIcon className="h-4 w-4 text-primary" />
            {who}
          </DialogTitle>
        </DialogHeader>

        {contact ? (
          <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)}>
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="details" data-testid="contact-tab-details">
                <Trans>Details</Trans>
              </TabsTrigger>
              <TabsTrigger value="conversations" data-testid="contact-tab-conversations">
                <MessagesSquare className="me-1 h-3.5 w-3.5" />
                <Trans>Conversations</Trans>
              </TabsTrigger>
            </TabsList>
            <TabsContent value="details" className="mt-4">
              <ContactDetails user={contact} />
            </TabsContent>
            <TabsContent value="conversations" className="mt-4">
              <ContactConversations user={contact} active={tab === 'conversations'} />
            </TabsContent>
          </Tabs>
        ) : (
          person && <StrangerDetails person={person} onAdded={setAdded} />
        )}

        <DialogFooter>
          <Button onClick={onClose}>
            <Trans>Done</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

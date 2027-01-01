import { useState, type ReactNode } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Trans, useLingui } from '@lingui/react/macro';
import { personKeys, User, type Conversation, type IContactProfile } from '@sdk';
import { StakeholderProjects } from '@src/components/stakeholders/StakeholderProjects';
import { Card, DetachButton } from '@src/components/stakeholders/rows';
import { FLOWPAD_CHANNEL } from '@src/components/stream-inbox-view/channel-owner';
import { Avatar, AvatarFallback, AvatarImage } from '@src/components/ui/avatar';
import { Dialog, DialogContent, DialogFooter, DialogTitle } from '@src/components/ui/dialog';
import { Button } from '@src/components/ui/button';
import { initialsFromLabel, personName } from '@src/components/conversation/participant-display';
import { Switch } from '@src/components/ui/switch';
import { addPersonContact, usePeople, type PersonRef } from '@src/components/contacts/person';
import { useProfileChannels } from '@src/hooks/use-participants';
import { errorMessage } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { formatDay } from '@src/utils/format-time-ago';
import { UntrustedBadge } from './trust-marks';
import { AddProfileRow } from '@src/components/contact-picker/AddProfileRow';
import { SourceChip, useChannelAttribution } from './channel-attribution';
import { deriveConversationTitle } from './conversation-title';

/** A contact known by an email alone: the channel family any mail source speaks. */
const EMAIL_CHANNEL = 'email';
/** How many conversations the card lists before "Show all". */
const RECENT = 10;

/** A profile a match linked in the last day: the card marks it "New". */
const NEW_FOR_MS = 24 * 60 * 60 * 1000;
function isNewlyLinked(at: string | undefined): boolean {
  return !!at && Date.now() - new Date(at).getTime() < NEW_FOR_MS;
}

/** The first line of the card: who it is, and how they are reached when that says more than the name. */
function Who({ name, address, picture, children }: { name: string; address?: string | null; picture?: string | null; children?: ReactNode }) {
  return (
    <div className="flex items-center gap-3">
      <Avatar>
        <AvatarImage src={picture ?? undefined} alt="" />
        <AvatarFallback className="text-sm font-medium text-muted-foreground">{initialsFromLabel(name)}</AvatarFallback>
      </Avatar>
      <div className="min-w-0">
        <DialogTitle className="truncate text-base">{name}</DialogTitle>
        {address && address !== name && <div className="truncate text-xs text-muted-foreground">{address}</div>}
      </div>
      {children}
    </div>
  );
}

function VerdictSwitch({ label, checked, onChange, testId }: { label: string; checked: boolean; onChange: (on: boolean) => void; testId: string }) {
  return (
    <label className="flex items-center gap-2 text-xs font-medium">
      {label}
      <Switch checked={checked} onCheckedChange={onChange} aria-label={label} data-testid={testId} />
    </label>
  );
}

/**
 * Somebody the user knows: the user's trust in them, their accounts, and where the two talk. The user's own card is
 * their accounts alone — they need no trusting, and every conversation is theirs.
 */
function ContactDetails({ user, name, onLeave }: { user: User; name: string; onLeave: () => void }) {
  const { t } = useLingui();
  const { attributionForChannel } = useChannelAttribution();
  const [adding, setAdding] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const canAddProfile = useProfileChannels().length > 0;
  const isMe = user.isLocal;
  // The actions answer the fresh row into `user`; this re-renders the card on it.
  const [, redraw] = useState(0);
  const act = (work: Promise<void>) => {
    setFailure(null);
    return work.then(
      () => redraw((n) => n + 1),
      (e) => setFailure(errorMessage(e, t`Could not save the change`)),
    );
  };
  // Their Flowpad identity (or bare email) is who they are here, listed first and never taken off.
  const identity: IContactProfile | null =
    user.email && (user.user_id || !user.profiles.length)
      ? { channel: user.user_id ? FLOWPAD_CHANNEL : EMAIL_CHANNEL, address: user.email }
      : null;
  const account = (p: IContactProfile) => {
    const attribution = attributionForChannel(p.channel);
    return (
      <div key={`${p.channel}:${p.address}`} className="flex items-center gap-3 px-3 py-2 text-sm">
        <SourceChip attribution={attribution} iconOnly />
        <span className="shrink-0 font-medium">{attribution?.label}</span>
        {isNewlyLinked(user.linked_at?.[`${p.channel}:${p.address}`]) && (
          <span
            className="rounded-full bg-emerald-500/15 px-1.5 text-[10px] font-semibold text-emerald-500"
            data-testid="contact-profile-new"
          >
            <Trans>New</Trans>
          </span>
        )}
        <span className="ms-auto truncate font-mono text-xs text-muted-foreground">{p.address}</span>
        {p === identity ? (
          <span className="size-[18px] shrink-0" />
        ) : (
          <DetachButton
            label={t`Remove ${p.address}`}
            onClick={() => void act(user.removeProfile(p.channel, p.address))}
            testId="contact-profile-remove"
          />
        )}
      </div>
    );
  };
  return (
    <div className="flex flex-col gap-3 text-sm" data-testid="contact-details">
      <Who name={name} address={user.email} picture={user.picture}>
        {isMe && (
          <span className="text-xs text-muted-foreground">
            <Trans>you</Trans>
          </span>
        )}
      </Who>
      {(!isMe || user.trusted) && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
          <VerdictSwitch label={t`Trusted`} checked={user.trusted} onChange={(v) => void act(user.setTrusted(v))} testId="contact-trusted" />
          {!isMe && (
            <VerdictSwitch label={t`Blocked`} checked={user.blocked} onChange={(v) => void act(user.setBlocked(v))} testId="contact-blocked-switch" />
          )}
          {!user.trusted && (
            <span className="ms-auto text-[10px] font-semibold text-yellow-400" data-testid="contact-blocked">
              <Trans>automations are blocked</Trans>
            </span>
          )}
        </div>
      )}
      <div className="flex flex-col divide-y rounded-md border" data-testid="contact-profiles">
        {identity && account(identity)}
        {user.profiles.map(account)}
        {adding ? (
          <AddProfileRow
            testId="contact-add-profile-row"
            onCancel={() => setAdding(false)}
            onSave={async ({ channel, address }) => {
              await act(user.addProfile(channel, address).then(() => setAdding(false)));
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
      {failure && <p className="text-xs text-destructive">{failure}</p>}
      {!isMe && <StakeholderProjects kind="person" entries={user.profiles} trusted={user.trusted} />}
      {!isMe && <RecentConversations person={user} onLeave={onLeave} />}
    </div>
  );
}

/** Where the user and a person talk, on every channel, the newest first; a row opens the conversation. */
function RecentConversations({ person, onLeave }: { person: User | PersonRef; onLeave: () => void }) {
  const { navigation } = useDockNavigation();
  const { attributionForConversation, attributionForChannel } = useChannelAttribution();
  const [all, setAll] = useState(false);
  // One more than is shown says whether there is anything behind "Show all".
  const limit = all ? undefined : RECENT + 1;
  const { data: found = [], isPending, isError } = useQuery({
    queryKey: ['contact-conversations', personKeys(person).join(), limit],
    queryFn: () => (person instanceof User ? person.conversations(limit) : User.conversationsWith(person, limit)),
    placeholderData: keepPreviousData,
  });
  const note = isPending ? (
    <Trans>Loading…</Trans>
  ) : isError ? (
    <Trans>Could not load the conversations.</Trans>
  ) : found.length ? null : (
    <Trans>No conversations yet.</Trans>
  );
  const row = (conv: Conversation) => {
    // Flowpad's own chat wears no chip in a list of its own; here every row says where it is.
    const attribution = attributionForConversation(conv) ?? attributionForChannel(conv.channel || FLOWPAD_CHANNEL);
    return (
      <button
        key={conv.id}
        type="button"
        className="flex items-center gap-3 px-3 py-2 text-start hover:bg-accent"
        onClick={() => {
          navigation.openDock(conv.dockPointer);
          onLeave();
        }}
        data-testid={`contact-conversation-${conv.id}`}
      >
        <SourceChip attribution={attribution} iconOnly />
        <span className="min-w-0 flex-1 truncate">{deriveConversationTitle(conv)}</span>
        <span className="shrink-0 text-xs text-muted-foreground">{formatDay(conv.recency)}</span>
      </button>
    );
  };
  return (
    <Card title={<Trans>Recent conversations</Trans>} testId="contact-conversations">
      {note ? (
        <p className="px-3 py-2 text-xs text-muted-foreground">{note}</p>
      ) : (
        <div className="flex max-h-72 flex-col divide-y overflow-y-auto">{(all ? found : found.slice(0, RECENT)).map(row)}</div>
      )}
      {!all && found.length > RECENT && (
        <button
          type="button"
          className="px-3 py-2 text-start text-xs text-muted-foreground hover:bg-accent"
          onClick={() => setAll(true)}
          data-testid="contact-conversations-all"
        >
          <Trans>Show all</Trans>
        </button>
      )}
    </Card>
  );
}

/**
 * Somebody who is not a contact yet is an untrusted person: the card says so and offers the same two
 * verdicts their chip does. Either one adds them to the contacts; just opening the card saves nothing.
 */
function StrangerDetails({
  person,
  onAdded,
  onLeave,
}: {
  person: PersonRef;
  onAdded: (contact: User) => void;
  onLeave: () => void;
}) {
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
      <Who name={personName(person)} address={address}>
        <UntrustedBadge className="ms-auto me-6" />
      </Who>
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
      <RecentConversations person={person} onLeave={onLeave} />
    </div>
  );
}

/**
 * A person's card, on one page. Opened on a `user` from the address book, or on a `person` wherever a name is drawn —
 * their contact when the user has one, the user's own card for the user, else the untrusted card.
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
  const known = usePeople();
  const [added, setAdded] = useState<User | null>(null);
  const { contact: found, isMe } = known(person);
  const contact = user ?? added ?? found;

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md" data-testid="contact-dialog" aria-describedby={undefined}>
        {contact ? (
          <ContactDetails user={contact} name={known(contact).name} onLeave={onClose} />
        ) : (
          // The user is never a stranger: their own row is on its way.
          person && !isMe && <StrangerDetails person={person} onAdded={setAdded} onLeave={onClose} />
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

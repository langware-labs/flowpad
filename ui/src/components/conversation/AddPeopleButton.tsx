import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { UserPlus } from 'lucide-react';
import { foldAddress, type Conversation, type ConversationParticipant } from '@sdk';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { errorMessage } from '@src/lib/error-message';

/**
 * Add people to a channel conversation, at the end of its participants line. What adding means is the
 * channel's own (`channel_spec.people`): on email the person is copied from the next reply on; a channel
 * that keeps its own list shows the button disabled, saying where people are added.
 */
export function AddPeopleButton({ conversation, channelName }: { conversation: Conversation; channelName?: string }) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const spec = conversation.channel_spec;
  // The channel as the person knows it (the source's own label), never a driver's title.
  const channel = channelName || spec?.title || '';
  const can = spec?.people === 'recipients';
  const known = new Set((conversation.participants ?? []).map((p) => foldAddress(p.address)));
  const people = picked.flatMap((p) => (p.email ? [{ address: p.email, name: p.name ?? null }] : []));
  const fresh = people.filter((p) => !known.has(foldAddress(p.address)));
  const add = async () => {
    if (!fresh.length || busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await conversation.changePeople({ add: fresh });
      setOpen(false);
      setPicked([]);
    } catch (e) {
      setFailure(errorMessage(e, t`Could not add people`));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Popover
      open={open && can}
      onOpenChange={(next) => {
        setOpen(next);
        setPicked([]);
        setFailure(null);
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-muted-foreground hover:text-foreground disabled:opacity-60 disabled:hover:text-muted-foreground"
          disabled={!can}
          title={can ? undefined : t`People are added in ${channel}, not here.`}
          aria-label={t`Add people`}
          data-testid="conversation-add-people"
        >
          <UserPlus className="size-3" aria-hidden />
          {t`Add`}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 space-y-3 p-3">
        <p className="text-xs">{t`They are copied on your next reply. Nothing is sent now.`}</p>
        <ContactPicker
          value={picked}
          onChange={setPicked}
          taken={(p) => !!p.email && known.has(foldAddress(p.email))}
          placeholder={t`Search a contact or type an email`}
          testId="conversation-add-people-picker"
        />
        {failure && (
          <p className="text-xs text-destructive" role="alert">
            {failure}
          </p>
        )}
        {picked.length > people.length && (
          <p className="text-xs text-muted-foreground">{t`A contact with no email address cannot be copied.`}</p>
        )}
        {people.length > 0 && !fresh.length && (
          <p className="text-xs text-muted-foreground">{t`Already a participant`}</p>
        )}
        <Button size="sm" disabled={!fresh.length || busy} onClick={() => void add()} data-testid="conversation-add-people-confirm">
          {busy ? t`Adding…` : t`Add people`}
        </Button>
      </PopoverContent>
    </Popover>
  );
}

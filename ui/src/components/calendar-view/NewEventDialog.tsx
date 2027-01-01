/**
 * A new Flowpad event: its title, when it is, and who is invited. It is made on the person's own Flowpad calendar;
 * the invited people get the invitation as a message in a conversation with them.
 */
import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, Zap } from 'lucide-react';
import type { ConversationParticipant, DataSource } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { localZone } from '@src/components/automations/time-zone';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { useIsMobile } from '@src/hooks/use-mobile';
import { Textarea } from '@src/components/ui/textarea';
import { Label } from '@src/components/ui/label';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { invitedPerson, sendInvite, type EventInvite, type InvitedPerson } from './event-invite';
import { dayKey } from './week-grid';

const pad = (n: number) => String(n).padStart(2, '0');
const timeOf = (at: Date) => `${pad(at.getHours())}:${pad(at.getMinutes())}`;

/** The next full hour: what a new event starts at until the person says otherwise. */
function nextHour(): Date {
  const at = new Date();
  at.setHours(at.getHours() + 1, 0, 0, 0);
  return at;
}

interface Props {
  /** The person's own Flowpad calendar: where the event is made. */
  calendar: DataSource;
  /** The time it opens on — the slot pressed on the grid; none = the next full hour, for half an hour. */
  start?: Date;
  end?: Date;
  onClose: () => void;
  /** The new entry's id, once it is on the calendar. */
  onCreated: (entryId: string, date: string) => void;
}

export function NewEventDialog({ calendar, start: opensAt, end: closesAt, onClose, onCreated }: Props) {
  const { t } = useLingui();
  const { cloudUser } = useAuth();
  const { localUser } = useLocalUser();
  const mobile = useIsMobile();
  const { navigation, currentDock } = useDockNavigation();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [unlinked, setUnlinked] = useState<{ id: string; conversation_id: string; message_id: string }>();
  const [opens] = useState(() => opensAt ?? nextHour());
  const [day, setDay] = useState(() => dayKey(opens));
  const [from, setFrom] = useState(() => timeOf(opens));
  const [to, setTo] = useState(() => timeOf(closesAt ?? new Date(opens.getTime() + 30 * 60_000)));
  const [people, setPeople] = useState<ConversationParticipant[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const start = new Date(`${day}T${from}`);
  const end = new Date(`${day}T${to}`);
  const timed = !Number.isNaN(start.getTime()) && !Number.isNaN(end.getTime());
  const ready = !!title.trim() && timed && end > start;

  const create = async () => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      // The invitation was delivered. A retry here must never send or create a second time.
      if (unlinked) {
        const { id, ...link } = unlinked;
        await calendar.updateItem(id, link);
        onCreated(id, day);
        return;
      }
      const organizer: InvitedPerson = {
        name: cloudUser?.name || localUser?.name || '',
        address: (cloudUser?.email || cloudUser?.id || '').toLowerCase(),
      };
      const attendees = people.map(invitedPerson).filter((p): p is InvitedPerson => p !== null);
      const event = {
        title: title.trim(), start: start.toISOString(), end: end.toISOString(),
        ...(description.trim() ? { text: description.trim() } : {}),
      };
      const made = await calendar.createItem({
        ...event,
        timezone: localZone(),
        organizer: { ...organizer, me: true },
        attendees,
      });
      if (attendees.length) {
        const invite: EventInvite = { event_id: made.origin.key, ...event, organizer, attendees };
        let sent;
        try {
          sent = await sendInvite(invite, people, t`Invitation: ${event.title}`);
        } catch (err) {
          // Nobody was told: an event its people never heard of is not kept, and pressing Create again makes it once.
          await calendar.deleteItem(made.item_id).catch(() => undefined);
          throw err;
        }
        const link = { conversation_id: sent.conversationId, message_id: sent.messageId };
        try {
          await calendar.updateItem(made.item_id, link);
        } catch (err) {
          setUnlinked({ id: made.item_id, ...link });
          throw err;
        }
      }
      onCreated(made.item_id, day);
    } catch (err) {
      setError(errorMessage(err, String(err)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(next) => !next && !saving && onClose()}>
      <DialogContent className={mobile ? 'px-4 [&_input]:min-w-0 [&_input]:min-h-11 [&_button]:min-h-11' : 'sm:max-w-lg'} data-testid="new-event-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>New event</Trans>
          </DialogTitle>
        </DialogHeader>
        <fieldset className="min-w-0 space-y-4" disabled={saving || !!unlinked}>
          <div className="space-y-1">
            <Label htmlFor="new-event-title">
              <Trans>Title</Trans>
              <span className="ms-1 text-destructive">*</span>
            </Label>
            <Input
              id="new-event-title"
              autoFocus
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              data-testid="new-event-title"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="new-event-day">
              <Trans>When</Trans>
              <span className="ms-1 text-destructive">*</span>
            </Label>
            <div className={mobile ? 'grid grid-cols-[1fr_auto_1fr] items-center gap-2' : 'flex items-center gap-2'}>
              <Input
                id="new-event-day"
                type="date"
                className={mobile ? 'col-span-3' : 'flex-1'}
                value={day}
                onChange={(e) => setDay(e.target.value)}
                data-testid="new-event-day"
              />
              <Input
                type="time"
                className={mobile ? 'w-full' : 'w-28'}
                value={from}
                onChange={(e) => setFrom(e.target.value)}
                aria-label={t`Starts`}
                data-testid="new-event-from"
              />
              <span className="text-muted-foreground">–</span>
              <Input
                type="time"
                className={mobile ? 'w-full' : 'w-28'}
                value={to}
                onChange={(e) => setTo(e.target.value)}
                aria-label={t`Ends`}
                data-testid="new-event-to"
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label>
              {mobile ? t`Guests` : t`People`}
            </Label>
            <ContactPicker
              value={people}
              onChange={setPeople}
              excludeUserId={cloudUser?.id ?? null}
              disabled={saving || !!unlinked}
              testId="new-event-people"
            />
            <p className="text-xs text-muted-foreground">
              <Trans>They get the invitation as a message.</Trans>
            </p>
          </div>
          {(mobile || description) && (
            <div className="space-y-1">
              <Label htmlFor="event-description"><Trans>Description</Trans></Label>
              <Textarea id="event-description" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
          )}
          {unlinked && <p className="text-sm"><Trans>Event created and invitation sent. Retry linking the conversation.</Trans></p>}
          {error && (
            <p
              className="rounded-md border border-destructive bg-destructive/10 p-2 text-xs text-foreground"
              role="alert"
              data-testid="new-event-error"
            >
              {error}
            </p>
          )}
        </fieldset>
        <DialogFooter>
          {/* An automation instead: its own form opens on this time, and comes back here. */}
          <Button
            variant="ghost"
            className="me-auto text-muted-foreground"
            title={t`Runs by itself at this time`}
            disabled={saving || !day || !from}
            onClick={() =>
              navigation.openDock(
                DockPointer.forAutomations({ creating: 'schedule', at: `${day}T${from}`, back: currentDock?.toUrl() }),
              )
            }
            data-testid="new-event-automation"
          >
            <Zap />
            <Trans>New automation</Trans>
          </Button>
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            <Trans>Cancel</Trans>
          </Button>
          <Button onClick={() => void create()} disabled={!ready || saving} data-testid="new-event-create">
            {saving && <Loader2 className="animate-spin" />}
            {unlinked ? t`Retry link` : t`Create event`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

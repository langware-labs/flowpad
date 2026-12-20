/**
 * A new Flowpad event: its title, when it is, and who is invited. It is made on the person's own Flowpad calendar;
 * the invited people get the invitation as a message in a conversation with them.
 */
import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import type { ConversationParticipant, DataSource } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { localZone } from '@src/components/automations/time-zone';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { errorMessage } from '@src/lib/error-message';
import { invitedPerson, sendInvite, type EventInvite, type InvitedPerson } from './event-invite';

const pad = (n: number) => String(n).padStart(2, '0');
const dateOf = (at: Date) => `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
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
  onCreated: (entryId: string) => void;
}

export function NewEventDialog({ calendar, start: opensAt, end: closesAt, onClose, onCreated }: Props) {
  const { t } = useLingui();
  const { cloudUser } = useAuth();
  const { localUser } = useLocalUser();
  const [title, setTitle] = useState('');
  const [opens] = useState(() => opensAt ?? nextHour());
  const [day, setDay] = useState(() => dateOf(opens));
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
    setSaving(true);
    setError(null);
    try {
      const organizer: InvitedPerson = {
        name: cloudUser?.name || localUser?.name || '',
        address: (cloudUser?.email || cloudUser?.id || '').toLowerCase(),
      };
      const attendees = people.map(invitedPerson).filter((p): p is InvitedPerson => p !== null);
      const event = { title: title.trim(), start: start.toISOString(), end: end.toISOString() };
      const made = await calendar.createItem({
        ...event,
        timezone: localZone(),
        organizer: { ...organizer, me: true },
        attendees,
      });
      if (attendees.length) {
        const invite: EventInvite = { event_id: made.origin.key, ...event, organizer, attendees };
        try {
          const sent = await sendInvite(invite, people, t`Invitation: ${event.title}`);
          await calendar.updateItem(made.item_id, { conversation_id: sent.conversationId, message_id: sent.messageId });
        } catch (err) {
          // Nobody was told: an event its people never heard of is not kept, and pressing Create again makes it once.
          await calendar.deleteItem(made.item_id).catch(() => undefined);
          throw err;
        }
      }
      onCreated(made.item_id);
    } catch (err) {
      setError(errorMessage(err, String(err)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(next) => !next && !saving && onClose()}>
      <DialogContent className="sm:max-w-lg" data-testid="new-event-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>New event</Trans>
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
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
            <div className="flex items-center gap-2">
              <Input
                id="new-event-day"
                type="date"
                className="flex-1"
                value={day}
                onChange={(e) => setDay(e.target.value)}
                data-testid="new-event-day"
              />
              <Input
                type="time"
                className="w-28"
                value={from}
                onChange={(e) => setFrom(e.target.value)}
                aria-label={t`Starts`}
                data-testid="new-event-from"
              />
              <span className="text-muted-foreground">–</span>
              <Input
                type="time"
                className="w-28"
                value={to}
                onChange={(e) => setTo(e.target.value)}
                aria-label={t`Ends`}
                data-testid="new-event-to"
              />
            </div>
          </div>
          <div className="space-y-1">
            <Label>
              <Trans>People</Trans>
            </Label>
            <ContactPicker
              value={people}
              onChange={setPeople}
              excludeUserId={cloudUser?.id ?? null}
              disabled={saving}
              testId="new-event-people"
            />
            <p className="text-xs text-muted-foreground">
              <Trans>They get the invitation as a message.</Trans>
            </p>
          </div>
          {error && (
            <p
              className="rounded-md border border-destructive bg-destructive/10 p-2 text-xs text-foreground"
              role="alert"
              data-testid="new-event-error"
            >
              {error}
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            <Trans>Cancel</Trans>
          </Button>
          <Button onClick={() => void create()} disabled={!ready || saving} data-testid="new-event-create">
            {saving && <Loader2 className="animate-spin" />}
            <Trans>Create event</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

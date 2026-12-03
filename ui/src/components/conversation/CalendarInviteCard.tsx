import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, Loader2 } from 'lucide-react';
import { FSRef, FlowMessage, TypeId, type InviteAnswer } from '@sdk';
import { Button } from '@src/components/ui/button';
import { EventCard, useIcsEvents } from '@src/components/ics-viewer/IcsViewer';

/**
 * The calendar invite a channel message carries (`file`, its `.ics` attachment), as the event card, and —
 * on a channel that answers invites (`canAnswer`) — Yes / No / Maybe. Renders nothing until the file
 * reads as a calendar.
 */
export function CalendarInviteCard({ fm, file, canAnswer }: { fm: FlowMessage; file: string; canAnswer: boolean }) {
  const { t } = useLingui();
  const fsRef = useMemo(() => (fm.id ? new FSRef(file, new TypeId(FlowMessage.type, fm.id)) : null), [file, fm.id]);
  const event = useIcsEvents(fsRef).events?.[0];
  // What this click chose, until the message itself says (its `rsvp`, set by `answerInvite`).
  const [picked, setPicked] = useState<InviteAnswer | null>(null);
  const [sending, setSending] = useState<InviteAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answer = picked ?? fm.rsvp ?? '';

  if (!event) return null;

  const answers: { value: InviteAnswer; label: string }[] = [
    { value: 'accepted', label: t`Yes` },
    { value: 'declined', label: t`No` },
    { value: 'tentative', label: t`Maybe` },
  ];
  const send = async (value: InviteAnswer) => {
    setSending(value);
    setError(null);
    try {
      await fm.answerInvite(value);
      setPicked(value);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(null);
    }
  };

  return (
    <div className="ms-10 mt-1 max-w-md" data-testid="calendar-invite">
      <EventCard event={event} />
      {canAnswer && event.method === 'REQUEST' && (
        <div className="mt-2 flex items-center gap-2" role="group" aria-label={t`Your answer`}>
          <span className="text-xs text-muted-foreground">
            <Trans>Going?</Trans>
          </span>
          {answers.map(({ value, label }) => (
            <Button
              key={value}
              size="sm"
              variant={answer === value ? 'default' : 'outline'}
              aria-pressed={answer === value}
              disabled={sending !== null}
              onClick={() => void send(value)}
              data-testid={`calendar-invite-${value}`}
            >
              {sending === value ? <Loader2 className="animate-spin" /> : answer === value && <Check />}
              {label}
            </Button>
          ))}
        </div>
      )}
      {error && (
        <p
          className="mt-2 rounded-md border border-destructive bg-destructive/10 p-2 text-xs text-foreground"
          role="alert"
          data-testid="calendar-invite-error"
        >
          {error}
        </p>
      )}
    </div>
  );
}

import { useLingui } from '@lingui/react/macro';
import { eventOf, PARTSTAT } from '@src/components/calendar-view/entry-event';
import type { EventInvite } from '@src/components/calendar-view/event-invite';
import { useAnswerEvent, useOwnEvent } from '@src/components/calendar-view/use-calendar';
import { heldFor } from '@src/components/errors/errors-of';
import { useErrors } from '@src/components/errors/ErrorsProvider';
import { AnswerRow } from '@src/components/ics-viewer/AnswerRow';
import { EventCard } from '@src/components/ics-viewer/IcsViewer';
import type { IcsEvent } from '@src/components/ics-viewer/parse-ics';

/**
 * The Flowpad event a message invites its readers to (`invite`, the value it carries), as the event card. Once the
 * event is on the reader's own calendar the card shows it as it is there — everyone's answers — and, for someone
 * invited, Yes / No / Maybe.
 */
export function EventInviteCard({ invite }: { invite: EventInvite }) {
  const { t } = useLingui();
  const { entry, source, spec } = useOwnEvent(invite.event_id);
  const answerFor = useAnswerEvent();
  const { errors } = useErrors();
  const start = new Date(invite.start);
  const end = new Date(invite.end);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return null;

  const event: IcsEvent = entry
    ? eventOf(entry, (name) => t`${name} (you)`)
    : {
        title: invite.title,
        start,
        end,
        allDay: !!invite.all_day,
        zone: null,
        location: invite.location ?? '',
        description: invite.text ?? '',
        link: null,
        organizer: invite.organizer.name || invite.organizer.address,
        attendees: (invite.attendees ?? []).map((p) => ({ name: p.name || p.address, status: PARTSTAT.none })),
        recurring: false,
        method: '',
      };
  const answer = entry && answerFor(entry, source, spec);
  return (
    <div className="ms-10 mt-1 max-w-md" data-testid="event-invite" data-event={invite.event_id}>
      <EventCard event={event} />
      {answer && (
        <AnswerRow
          answer={PARTSTAT[entry.data.my_answer ?? 'none']}
          onAnswer={(value) => answer(value)}
          held={heldFor(errors, source, entry)}
        />
      )}
    </div>
  );
}

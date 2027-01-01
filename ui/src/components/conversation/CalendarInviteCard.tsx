import { useMemo, useState } from 'react';
import { FSRef, FlowMessage, TypeId, type InviteAnswer } from '@sdk';
import { AnswerRow } from '@src/components/ics-viewer/AnswerRow';
import { EventCard, useIcsEvents } from '@src/components/ics-viewer/IcsViewer';

/**
 * The calendar invite a channel message carries (`file`, its `.ics` attachment), as the event card, and —
 * on a channel that answers invites (`canAnswer`) — Yes / No / Maybe. Renders nothing until the file
 * reads as a calendar.
 */
export function CalendarInviteCard({ fm, file, canAnswer }: { fm: FlowMessage; file: string; canAnswer: boolean }) {
  const fsRef = useMemo(() => (fm.id ? new FSRef(file, new TypeId(FlowMessage.type, fm.id)) : null), [file, fm.id]);
  const event = useIcsEvents(fsRef).events?.[0];
  // What this click chose, until the message itself says (its `rsvp`, set by `answerInvite`).
  const [picked, setPicked] = useState<InviteAnswer | null>(null);

  if (!event) return null;

  return (
    <div className="ms-10 mt-1 max-w-md" data-testid="calendar-invite">
      <EventCard event={event} />
      {canAnswer && event.method === 'REQUEST' && (
        <AnswerRow
          answer={picked ?? fm.rsvp ?? ''}
          onAnswer={async (value) => {
            await fm.answerInvite(value);
            setPicked(value);
          }}
        />
      )}
    </div>
  );
}

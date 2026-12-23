/** A calendar entry as the event card draws it. No React here. */
import { localZone } from '@src/components/automations/time-zone';
import type { IcsEvent } from '@src/components/ics-viewer/parse-ics';
import { attendeeName, type CalendarEntry } from './calendar-entries';

/** A calendar answer in the event card's words (RFC 5545 PARTSTAT). */
export const PARTSTAT = {
  none: 'needs-action',
  accepted: 'accepted',
  maybe: 'tentative',
  declined: 'declined',
} as const;
/** The answer row's words, as a calendar entry keeps them. */
export const ANSWER = { accepted: 'accepted', tentative: 'maybe', declined: 'declined' } as const;

/** The entry as an event; `you` says a name is the reader's own ("Noa (you)"). */
export function eventOf(entry: CalendarEntry, you: (name: string) => string): IcsEvent {
  const { data } = entry;
  const named = (p: { name?: string; address?: string; me?: boolean }) =>
    p.me ? you(attendeeName(p)) : attendeeName(p);
  return {
    title: data.title ?? '',
    start: entry.start,
    end: entry.end,
    allDay: !!data.all_day,
    // Said only when it was written in another zone than the reader's.
    zone: data.timezone && data.timezone !== localZone() ? data.timezone : null,
    location: data.location ?? '',
    description: data.text ?? '',
    link: data.join_url || null,
    organizer: data.organizer ? named(data.organizer) : '',
    attendees: (data.attendees ?? []).map((p) => ({ name: named(p), status: PARTSTAT[p.answer ?? 'none'] })),
    recurring: !!data.series,
    method: '',
  };
}

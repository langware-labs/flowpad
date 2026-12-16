/**
 * What the Calendar page shows, out of the stored items of the calendar sources: which entries are upcoming, which
 * are past, and the days they are listed under. No React here.
 */
import {
  CALENDAR_ENTRY_KIND,
  ExpressionNode,
  QueryFilter,
  QueryRequest,
  SourceItem,
  type CalendarAttendee,
  type CalendarEntryData,
} from '@sdk';

/** One entry, its times as this browser's dates. */
export interface CalendarEntry {
  id: string;
  sourceId: string;
  start: Date;
  /** Exclusive, all-day entries included. */
  end: Date;
  data: CalendarEntryData;
}

export interface CalendarDay {
  /** Local midnight. */
  day: Date;
  entries: CalendarEntry[];
}

const entriesRequest = (name: string, sourceIds: readonly string[], narrowed: ExpressionNode[]): QueryRequest =>
  new QueryRequest({
    type: SourceItem.type,
    scope: [],
    name,
    query: new QueryFilter({
      match: new ExpressionNode({
        op: '$AND',
        operands: [
          new ExpressionNode({ op: '$EQ', operands: ['kind', CALENDAR_ENTRY_KIND] }),
          new ExpressionNode({ op: '$IN', operands: ['data_source_id', [...sourceIds].sort()] }),
          ...narrowed,
        ],
      }),
      order_by: [{ occurred_at: 'asc' }, { id: 'asc' }],
      limit: 500,
    }),
  });

/** Every stored entry of these calendars, in time order: a source keeps only its own window, so this is bounded. */
export const calendarEntriesRequest = (sourceIds: readonly string[]): QueryRequest =>
  entriesRequest('calendar:entries', sourceIds, []);

/** The unanswered entries on `today` (local midnight), and perhaps an all-day one of tomorrow: `unansweredToday` is
 *  exact. Bounded by the entry's END, so one that began earlier and still runs is in it. */
export const unansweredTodayRequest = (sourceIds: readonly string[], today: Date): QueryRequest => {
  const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
  return entriesRequest('calendar:unanswered-today', sourceIds, [
    new ExpressionNode({ op: '$EQ', operands: ['data.my_answer', 'none'] }),
    new ExpressionNode({ op: '$LT', operands: ['occurred_at', tomorrow.toISOString()] }),
    new ExpressionNode({ op: '$GE', operands: ['data.end', today.toISOString()] }),
  ]);
};

/** An all-day date is a calendar day, not a moment: the day it names, wherever the reader is. */
function localDay(iso: string): Date {
  const at = new Date(iso);
  return new Date(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate());
}

/** The item as an entry; null for one that carries no usable times. */
export function toEntry(item: SourceItem): CalendarEntry | null {
  const data = item.data as CalendarEntryData | null;
  if (!item.id || !data?.start || !data.end) return null;
  const read = data.all_day ? localDay : (iso: string) => new Date(iso);
  const start = read(data.start);
  const end = read(data.end);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return null;
  return { id: item.id, sourceId: item.data_source_id, start, end, data };
}

export const dayOf = (at: Date): Date => new Date(at.getFullYear(), at.getMonth(), at.getDate());

/** Over before today began. Everything of today, and what started earlier and still runs, is upcoming. */
export const isPast = (entry: CalendarEntry, now: Date): boolean => {
  const today = dayOf(now);
  // An entry with no length belongs to the day it starts on.
  return entry.end <= today && entry.start < today;
};

/** Somebody invited the person, and it is still on. */
export const isInvitation = ({ data }: CalendarEntry): boolean => !!data.my_answer && data.status !== 'cancelled';

/** An invitation the person has not answered. */
export const waitsForAnswer = (entry: CalendarEntry): boolean => isInvitation(entry) && entry.data.my_answer === 'none';

/**
 * Entries under the day they are on: upcoming from today on, past from the latest day back. An entry that began
 * before today and still runs is listed today. All-day ones lead their day.
 */
export function byDay(entries: CalendarEntry[], now: Date, past: boolean): CalendarDay[] {
  const today = dayOf(now);
  const days = new Map<number, CalendarDay>();
  for (const entry of entries) {
    if (isPast(entry, now) !== past) continue;
    const began = dayOf(entry.start);
    const day = !past && began < today ? today : began;
    const held = days.get(day.getTime());
    if (held) held.entries.push(entry);
    else days.set(day.getTime(), { day, entries: [entry] });
  }
  for (const { entries: listed } of days.values()) {
    listed.sort(
      (a, b) =>
        Number(!!b.data.all_day) - Number(!!a.data.all_day) ||
        a.start.getTime() - b.start.getTime() ||
        (a.data.title ?? '').localeCompare(b.data.title ?? ''),
    );
  }
  return [...days.values()].sort((a, b) => (past ? -1 : 1) * (a.day.getTime() - b.day.getTime()));
}

/** How many of the entries listed under Today wait for the person's answer. */
export const unansweredToday = (entries: CalendarEntry[], now: Date): number =>
  byDay(entries, now, false)
    .find(({ day }) => day.getTime() === dayOf(now).getTime())
    ?.entries.filter(waitsForAnswer).length ?? 0;

const formatters = new Map<string, Intl.DateTimeFormat>();
/** A date formatter, built once per locale and shape: one costs more than the hundreds of rows it formats. */
export function formatter(locale: string | undefined, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${locale ?? ''}|${JSON.stringify(options)}`;
  let held = formatters.get(key);
  if (!held) formatters.set(key, (held = new Intl.DateTimeFormat(locale, options)));
  return held;
}

/** "10:00 – 10:15 AM", in the reader's zone; one that ends on another day names that day. Not for all-day entries. */
export function timeRange({ start, end }: CalendarEntry, locale?: string): string {
  const time = formatter(locale, { timeStyle: 'short' });
  if (dayOf(start).getTime() === dayOf(end).getTime()) return time.formatRange(start, end);
  const ends = formatter(locale, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
  return `${time.format(start)} – ${ends.format(end)}`;
}

/** Who someone is on an entry: their name, else their whole address (a room or a list often has only that). */
export const attendeeName = (p: CalendarAttendee): string => p.name || p.address || '';

const shortName = (p: CalendarAttendee): string => (p.name ? p.name.split(/\s+/)[0] : (p.address ?? '').split('@')[0]);

/** Who else is on it, short: "Dana, Lior, Maya", "Dana, Amit +4"; whoever set it up when no one is listed. */
export function othersOn({ attendees, organizer }: CalendarEntryData): string {
  const others = (attendees ?? []).filter((p) => !p.me);
  const people = (others.length ? others : organizer && !organizer.me ? [organizer] : [])
    .map(shortName)
    .filter(Boolean);
  return people.length > 3 ? `${people.slice(0, 2).join(', ')} +${people.length - 2}` : people.join(', ');
}

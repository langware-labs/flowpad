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
  type AutomationOccurrence,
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

/** One run of an automation, as a row of the calendar: at its time, or the whole day for one that runs all day long. */
export interface AutomationRun {
  id: string;
  start: Date;
  /** Exclusive for an all-day row; the start itself for a run at a time. */
  end: Date;
  run: AutomationOccurrence;
}

/** What the calendar lists: an entry of a calendar, or a run of an automation. */
export type CalendarRow = CalendarEntry | AutomationRun;

export const isRun = (row: CalendarRow): row is AutomationRun => 'run' in row;
/** The person's own "Remind me", no automation: said, counted and opened apart from them. */
export const isReminder = (row: AutomationRun): boolean => !!row.run.reminds;

/** A day's runs as they are counted, and folded when several: its automations, then its reminders. */
export const runGroups = (runs: AutomationRun[]): AutomationRun[][] =>
  [runs.filter((r) => !isReminder(r)), runs.filter(isReminder)].filter((group) => group.length > 0);

export interface CalendarDay {
  /** Local midnight. */
  day: Date;
  entries: CalendarRow[];
  /** The runs among them (`runGroups`), in the same order: several of a group are listed as one row. */
  runs: AutomationRun[][];
}

/** The stored entries of these calendars that also match `narrowed`, in time order. */
export const entriesRequest = (name: string, sourceIds: readonly string[], narrowed: ExpressionNode[]): QueryRequest =>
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

/** The entries of today and tomorrow, from `today` (local midnight) on, and every later invitation with no answer yet.
 *  Bounded by the entry's END, so one that began earlier and still runs is in it. */
export const soonRequest = (sourceIds: readonly string[], today: Date): QueryRequest =>
  entriesRequest('calendar:soon', sourceIds, [
    new ExpressionNode({ op: '$GE', operands: ['data.end', today.toISOString()] }),
    new ExpressionNode({
      op: '$OR',
      operands: [
        new ExpressionNode({ op: '$LT', operands: ['occurred_at', addDays(today, 2).toISOString()] }),
        new ExpressionNode({ op: '$EQ', operands: ['data.my_answer', 'none'] }),
      ],
    }),
  ]);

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

/** "Today" / "Tomorrow" / "Mon, Dec 21": a day near now, in the reader's words. */
export function nearDay(at: Date, now: Date, locale?: string): string {
  const days = Math.round((dayOf(at).getTime() - dayOf(now).getTime()) / 86_400_000);
  if (Math.abs(days) > 1) return formatter(locale, { weekday: 'short', month: 'short', day: 'numeric' }).format(at);
  const near = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(days, 'day');
  return `${near.charAt(0).toLocaleUpperCase(locale)}${near.slice(1)}`;
}

/** "Today, 8:00 AM" / "Mon, Dec 21, 8:00 AM": a moment near now, in the reader's zone and words. */
export const dayAndTime = (at: Date, now: Date, locale?: string): string =>
  `${nearDay(at, now, locale)}, ${formatter(locale, { timeStyle: 'short' }).format(at)}`;

/** A run as a row of the calendar; null for one whose time does not read. */
export function toRun(run: AutomationOccurrence): AutomationRun | null {
  const start = run.all_day ? localDay(run.start) : new Date(run.start);
  if (Number.isNaN(start.getTime())) return null;
  const end = run.all_day ? new Date(start.getFullYear(), start.getMonth(), start.getDate() + 1) : start;
  return { id: run.id, start, end, run };
}

const allDay = (row: CalendarRow): boolean => (isRun(row) ? row.run.all_day : !!row.data.all_day);
const titleOf = (row: CalendarRow): string => (isRun(row) ? row.run.name : (row.data.title ?? ''));

export const dayOf = (at: Date): Date => new Date(at.getFullYear(), at.getMonth(), at.getDate());
export const addDays = (day: Date, n: number): Date => new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);

/** Over before today began. Everything of today, and what started earlier and still runs, is upcoming. */
export const isPast = (entry: Pick<CalendarRow, 'start' | 'end'>, now: Date): boolean => {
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
export function byDay(entries: CalendarRow[], now: Date, past: boolean): CalendarDay[] {
  const today = dayOf(now);
  const days = new Map<number, CalendarDay>();
  for (const entry of entries) {
    if (isPast(entry, now) !== past) continue;
    const began = dayOf(entry.start);
    const day = !past && began < today ? today : began;
    const held = days.get(day.getTime());
    if (held) held.entries.push(entry);
    else days.set(day.getTime(), { day, entries: [entry], runs: [] });
  }
  for (const held of days.values()) {
    const listed = held.entries;
    listed.sort(
      (a, b) =>
        Number(allDay(b)) - Number(allDay(a)) ||
        a.start.getTime() - b.start.getTime() ||
        titleOf(a).localeCompare(titleOf(b)),
    );
    held.runs = runGroups(listed.filter(isRun));
  }
  return [...days.values()].sort((a, b) => (past ? -1 : 1) * (a.day.getTime() - b.day.getTime()));
}

/** An invitation that waits for the person's answer. */
export interface Unanswered {
  entry: CalendarEntry;
  /** A repeating event with several dates to answer: `entry` is the next, and one answer is for all of them. */
  repeats: boolean;
}

/** The invitations with no answer that are not over, the first to start first; a repeating event is one of them. */
export function unanswered(entries: CalendarEntry[], now: Date): Unanswered[] {
  const series = new Map<string, Unanswered>();
  return entries
    .filter((entry) => waitsForAnswer(entry) && (entry.end > now || entry.start > now))
    .sort((a, b) => a.start.getTime() - b.start.getTime())
    .flatMap((entry) => {
      const key = entry.data.series && `${entry.sourceId}/${entry.data.series}`;
      const held = key ? series.get(key) : undefined;
      if (held) {
        held.repeats = true;
        return [];
      }
      const one = { entry, repeats: false };
      if (key) series.set(key, one);
      return [one];
    });
}

/** An event the person is expected at: one with hours, still on, that they did not answer No to. */
const attends = ({ data }: CalendarEntry): boolean =>
  !data.all_day && data.status !== 'cancelled' && data.my_answer !== 'declined';

/** A meeting going on at `now`. */
export const isRunning = (entry: CalendarEntry, now: Date): boolean =>
  attends(entry) && entry.start <= now && now < entry.end;

export const REMIND_FIRST_MIN = 15;
export const REMIND_LAST_MIN = 1;
export interface MeetingReminder {
  entry: CalendarEntry;
  /** The whole minutes until it starts. */
  minutes: number;
  /** The one right before the start; else the earlier one. */
  last: boolean;
}

/** The meetings to remind the person of at `now`: from 15 minutes before the start, and again 1 minute before.
 *  Calendar events only: an automation's run is never one of `entries`. */
export const remindersDue = (entries: CalendarEntry[], now: Date): MeetingReminder[] =>
  entries
    .filter(attends)
    .map((entry) => ({ entry, minutes: Math.ceil((entry.start.getTime() - now.getTime()) / 60_000) }))
    .filter(({ minutes }) => minutes > 0 && minutes <= REMIND_FIRST_MIN)
    .map((due) => ({ ...due, last: due.minutes <= REMIND_LAST_MIN }))
    .sort((a, b) => a.entry.start.getTime() - b.entry.start.getTime());

/** The meetings going on at `now`, the first to end first. */
export const runningNow = (entries: CalendarEntry[], now: Date): CalendarEntry[] =>
  entries.filter((e) => isRunning(e, now)).sort((a, b) => a.end.getTime() - b.end.getTime());

/** The whole minutes a running entry still has. */
export const minutesLeft = (entry: CalendarEntry, now: Date): number =>
  Math.ceil((entry.end.getTime() - now.getTime()) / 60_000);

const formatters = new Map<string, Intl.DateTimeFormat>();
/** A date formatter, built once per locale and shape: one costs more than the hundreds of rows it formats. */
export function formatter(locale: string | undefined, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${locale ?? ''}|${JSON.stringify(options)}`;
  let held = formatters.get(key);
  if (!held) formatters.set(key, (held = new Intl.DateTimeFormat(locale, options)));
  return held;
}

/** "10:00 – 10:15 AM", in the reader's zone; one that ends on another day names that day; a moment is its time alone.
 *  Not for all-day entries. */
export function timeRange({ start, end }: Pick<CalendarRow, 'start' | 'end'>, locale?: string): string {
  const time = formatter(locale, { timeStyle: 'short' });
  if (start.getTime() === end.getTime()) return time.format(start);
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

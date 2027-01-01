/**
 * What the Calendar page lists and where: the day an entry is under, what counts as past, and the words a row says.
 * Dates are local, as the page reads them; an all-day entry's stored date never moves with the reader's zone.
 */
import { describe, expect, it } from 'vitest';
import { SourceItem, type CalendarEntryData } from '@sdk';
import {
  byDay,
  isPast,
  othersOn,
  remindersDue,
  runningNow,
  timeRange,
  toEntry,
  toRun,
  unanswered,
  type CalendarEntry,
} from '@src/components/calendar-view/calendar-entries';

import {
  clearNow,
  isCleared,
  markShown,
  owed,
  resetMeetingMarks,
  silence,
  snooze,
  SNOOZE_MS,
} from '@src/components/calendar-view/meeting-marks';

const NOW = new Date(2026, 11, 16, 13, 0);
let n = 0;

const entry = (title: string, start: Date, end: Date, data: Partial<CalendarEntryData> = {}): CalendarEntry => {
  const item = new SourceItem({
    id: `00000000-0000-4000-8000-${String(++n).padStart(12, '0')}`,
    data_source_id: 's1',
    data: { title, start: start.toISOString(), end: end.toISOString(), ...data },
  });
  return toEntry(item)!;
};
const at = (day: number, hour = 0, minute = 0) => new Date(2026, 11, day, hour, minute);
const allDay = (title: string, first: string, after: string) =>
  entry(title, at(1), at(2), { all_day: true, start: `${first}T00:00:00Z`, end: `${after}T00:00:00Z` });
const listed = (entries: CalendarEntry[], past: boolean) =>
  byDay(entries, NOW, past).map((d) => [d.day.getDate(), d.entries.map((e) => e.data.title)]);

describe('the days', () => {
  it('lists today whole, then the days ahead; all-day entries lead their day', () => {
    const entries = [
      entry('standup', at(16, 10), at(16, 10, 15)),
      entry('tomorrow', at(17, 9), at(17, 10)),
      entry('review', at(16, 14), at(16, 15)),
      entry('yesterday', at(15, 9), at(15, 10)),
      allDay('out of office', '2026-12-16', '2026-12-17'),
    ];
    expect(listed(entries, false)).toEqual([
      [16, ['out of office', 'standup', 'review']],
      [17, ['tomorrow']],
    ]);
    expect(listed(entries, true)).toEqual([[15, ['yesterday']]]);
  });

  it('lists the past from the latest day back', () => {
    const entries = [
      entry('a', at(10, 9), at(10, 10)),
      entry('b', at(12, 9), at(12, 10)),
      entry('c', at(12, 8), at(12, 9)),
    ];
    expect(listed(entries, true)).toEqual([
      [12, ['c', 'b']],
      [10, ['a']],
    ]);
  });

  it('keeps an entry that still runs under today, and never in both lists', () => {
    const trip = allDay('trip', '2026-12-14', '2026-12-18');
    const ended = allDay('ended', '2026-12-14', '2026-12-16');
    expect(listed([trip, ended], false)).toEqual([[16, ['trip']]]);
    expect(listed([trip, ended], true)).toEqual([[14, ['ended']]]);
  });

  it('reads an all-day date as that day, wherever the reader is', () => {
    const day = allDay('holiday', '2026-12-20', '2026-12-21');
    expect([day.start.getDate(), day.start.getHours()]).toEqual([20, 0]);
  });

  it('a reminder with no length is on its day', () => {
    expect(isPast(entry('midnight', at(16), at(16)), NOW)).toBe(false);
  });

  it('leaves out an item with no times', () => {
    expect(
      toEntry(new SourceItem({ id: '00000000-0000-4000-8000-000000000000', data: { title: 'no times' } })),
    ).toBeNull();
  });
});

describe('a row', () => {
  it('says the time, and the day it ends when that is another', () => {
    expect(timeRange(entry('', at(16, 14), at(16, 15)), 'en-US').replace(/\s/g, ' ')).toBe('2:00 – 3:00 PM');
    expect(timeRange(entry('', at(16, 23), at(17, 1)), 'en-US').replace(/\s/g, ' ')).toBe('11:00 PM – Thu 1:00 AM');
  });

  it('names who else is on it, short', () => {
    const people = (...names: string[]) => ({
      attendees: [{ name: 'Noa Bar', me: true }, ...names.map((name) => ({ name }))],
    });
    const said = (data: Partial<CalendarEntryData>) => othersOn({ start: '', end: '', ...data });
    expect(said(people('Dana Levi', 'Lior Katz', 'Maya Oz'))).toBe('Dana, Lior, Maya');
    expect(said(people('Dana Levi', 'Amit Cohen', 'C', 'D', 'E', 'F'))).toBe('Dana, Amit +4');
    expect(said({ attendees: [{ address: 'dana@acme.test' }] })).toBe('dana');
    expect(said({ organizer: { name: 'Maya Oz' } })).toBe('Maya');
    expect(said({ organizer: { name: 'Noa Bar', me: true } })).toBe('');
  });
});

describe('unanswered', () => {
  const waits = { my_answer: 'none' } as const;

  it('holds every invitation with no answer that is not over, however far ahead', () => {
    const entries = [
      entry('later today', at(16, 15), at(16, 16), waits),
      entry('over since this morning', at(16, 9), at(16, 10), waits),
      entry('began yesterday, still on', at(15, 9), at(17, 10), waits),
      entry('called off', at(16, 15), at(16, 16), { ...waits, status: 'cancelled' }),
      entry('answered', at(16, 15), at(16, 16), { my_answer: 'maybe' }),
      entry('nobody invited me', at(16, 15), at(16, 16)),
      entry('in two weeks', at(30, 9), at(30, 10), waits),
      entry('tomorrow', at(17, 9), at(17, 10), waits),
    ];
    expect(unanswered(entries, NOW).map((u) => u.entry.data.title)).toEqual([
      'began yesterday, still on',
      'later today',
      'tomorrow',
      'in two weeks',
    ]);
  });

  it('holds a repeating event once, at its next date, answered for all of them only when several wait', () => {
    const weekly = { ...waits, series: 'weekly' };
    const entries = [
      entry('weekly 2', at(24, 9), at(24, 10), weekly),
      entry('weekly 1', at(17, 9), at(17, 10), weekly),
      entry('one moved date', at(18, 9), at(18, 10), { ...waits, series: 'accepted before' }),
    ];
    expect(unanswered(entries, NOW).map((u) => [u.entry.data.title, u.repeats])).toEqual([
      ['weekly 1', true],
      ['one moved date', false],
    ]);
  });
});

describe('automation runs', () => {
  const run = (name: string, start: string, all_day = false, reminds?: string) =>
    toRun({ id: `t_${name}`, trigger_id: 't', name, start, all_day, status: 'upcoming', runs: 0, reminds })!;

  it('lists a run among the entries of its day by its time, and a whole-day one first', () => {
    const rows = [
      entry('standup', at(16, 10), at(16, 10, 15)),
      run('summary', at(16, 8).toISOString()),
      run('watch', '2026-12-16T00:00:00Z', true),
      run('deploy check', at(16, 18).toISOString()),
      run('Dana', at(16, 19).toISOString(), false, 'conversation-1'),
    ];
    const [today] = byDay(rows, NOW, false);
    expect(today.entries.map((row) => ('run' in row ? row.run.name : row.data.title))).toEqual([
      'watch',
      'summary',
      'standup',
      'deploy check',
      'Dana',
    ]);
    // The day also holds its runs on their own, in the same order, several listed as one row: a reminder is no automation.
    expect(today.runs.map((group) => group.map((row) => row.run.name))).toEqual([['watch', 'summary', 'deploy check'], ['Dana']]);
  });

  it("keeps today's runs upcoming and yesterday's past; a run at a time reads as that time alone", () => {
    expect(isPast(run('today', at(16, 8).toISOString()), NOW)).toBe(false);
    expect(isPast(run('yesterday', at(15, 8).toISOString()), NOW)).toBe(true);
    expect(isPast(run('all yesterday', '2026-12-15T00:00:00Z', true), NOW)).toBe(true);
    expect(timeRange(run('summary', at(16, 8).toISOString()), 'en-US')).toBe('8:00 AM');
  });
});

describe('running now', () => {
  it('holds the meetings with hours that are on at this minute, the first to end first: nothing declined, cancelled, all-day, over or still ahead', () => {
    const entries = [
      entry('ends later', at(16, 12), at(16, 15)),
      entry('ends first, not answered', at(16, 12, 30), at(16, 13, 30), { my_answer: 'none' }),
      entry('began yesterday, still on', at(15, 9), at(16, 14)),
      entry('declined', at(16, 12), at(16, 14), { my_answer: 'declined' }),
      entry('called off', at(16, 12), at(16, 14), { status: 'cancelled' }),
      allDay('all day', '2026-12-16', '2026-12-17'),
      entry('just ended', at(16, 12), at(16, 13)),
      entry('starts in a minute', at(16, 13, 1), at(16, 14)),
    ];
    expect(runningNow(entries, NOW).map((e) => e.data.title)).toEqual([
      'ends first, not answered',
      'began yesterday, still on',
      'ends later',
    ]);
  });
});

describe('the reminders before a meeting', () => {
  const soon = (title: string, minutes: number, data: Partial<CalendarEntryData> = {}) =>
    entry(title, new Date(NOW.getTime() + minutes * 60_000), new Date(NOW.getTime() + (minutes + 30) * 60_000), data);

  it('is due from 15 minutes before the start, and again in the last minute, never for one the person skips', () => {
    const due = remindersDue(
      [
        soon('Too early', 16),
        soon('First', 15),
        soon('Opened late', 8),
        soon('Last', 1),
        soon('Started', 0),
        soon('Declined', 10, { my_answer: 'declined' }),
        soon('Cancelled', 10, { status: 'cancelled' }),
        entry('All day', at(16), at(17), { all_day: true }),
      ],
      NOW,
    );
    expect(due.map((d) => [d.entry.data.title, d.minutes, d.last])).toEqual([
      ['Last', 1, true],
      ['Opened late', 8, false],
      ['First', 15, false],
    ]);
  });

  it('shows each one once; a snooze brings the first back after 5 minutes, a dismissal ends both', () => {
    resetMeetingMarks();
    const meeting = soon('Design review', 15);
    expect(owed(meeting, false, NOW)).toBe(true);
    markShown(meeting, false);
    expect(owed(meeting, false, NOW)).toBe(false);
    snooze(meeting, NOW);
    expect(owed(meeting, false, new Date(NOW.getTime() + SNOOZE_MS - 1))).toBe(false);
    expect(owed(meeting, false, new Date(NOW.getTime() + SNOOZE_MS))).toBe(true);
    expect(owed(meeting, true, NOW)).toBe(true); // the last one is still to come
    silence(meeting);
    expect(owed(meeting, true, NOW)).toBe(false);
  });

  it('"Dismiss" on a meeting that is on now is remembered for that meeting alone', () => {
    resetMeetingMarks();
    const [on, other] = [soon('On now', -5), soon('Also on', -5)];
    clearNow(on);
    expect([isCleared(on), isCleared(other)]).toEqual([true, false]);
  });
});

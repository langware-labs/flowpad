import { describe, expect, it } from 'vitest';
import {
  dayKey,
  daysOf,
  minuteAt,
  momentOf,
  parseDay,
  placeDay,
  stepDay,
  weekNumber,
} from '@src/components/calendar-view/week-grid';
import { DockPointer } from '@src/navigation/DockPointer';

const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute);
const row = (name: string, start: Date, end: Date) => ({ name, start, end });

describe('the Day and Week views', () => {
  it('shows a day, or its week from Sunday, and steps by what it shows', () => {
    const thursday = at(24, 0);
    expect(daysOf('day', thursday).map(dayKey)).toEqual(['2026-12-24']);
    expect(daysOf('week', thursday).map((d) => d.getDate())).toEqual([20, 21, 22, 23, 24, 25, 26]);
    expect(daysOf('week', thursday, 1).map((d) => d.getDate())).toEqual([21, 22, 23, 24, 25, 26, 27]);
    expect(dayKey(stepDay('day', thursday, 1))).toBe('2026-12-25');
    expect(dayKey(stepDay('week', thursday, -1))).toBe('2026-12-17');
    expect(weekNumber(daysOf('week', thursday))).toBe(52);
    expect(weekNumber(daysOf('day', at(20, 0)))).toBe(52);
  });

  it('rides the address: no view is the week, and a day or a week names its date', () => {
    expect(DockPointer.forCalendar(null, { view: 'week' }).options).toEqual({});
    expect(DockPointer.forCalendar('e1', { view: 'day', date: '2026-12-24', show: ['b', 'a'] }).options).toEqual({
      view: 'day',
      date: '2026-12-24',
      show: 'a,b',
    });
    expect(DockPointer.forCalendar(null, { view: 'past' }).options).toEqual({ view: 'past' });
  });

  it('reads the day an address names, and today for one that names none', () => {
    expect(dayKey(parseDay('2026-12-24', at(1, 9)))).toBe('2026-12-24');
    expect(dayKey(parseDay('next week', at(1, 9)))).toBe('2026-12-01');
    expect(dayKey(parseDay(undefined, at(1, 9)))).toBe('2026-12-01');
  });

  it('places a row at its minutes, side by side with one at the same time', () => {
    const placed = placeDay(
      [
        row('standup', at(20, 10), at(20, 10, 15)),
        row('intro', at(20, 10), at(20, 11)),
        row('lunch', at(20, 12), at(20, 13)),
        row('tomorrow', at(21, 9), at(21, 10)),
      ],
      at(20, 0),
    );
    expect(placed.map((p) => [p.row.name, p.top, p.minutes, p.lane, p.lanes])).toEqual([
      ['standup', 600, 15, 0, 2],
      ['intro', 600, 60, 1, 2],
      ['lunch', 720, 60, 0, 1],
    ]);
  });

  it('cuts a row that runs past midnight to the day it is drawn on', () => {
    const late = row('deploy', at(20, 23), at(21, 1));
    expect(placeDay([late], at(20, 0)).map((p) => [p.top, p.minutes])).toEqual([[1380, 60]]);
    expect(placeDay([late], at(21, 0)).map((p) => [p.top, p.minutes])).toEqual([[0, 60]]);
  });

  it('turns a point on the grid into a quarter of an hour', () => {
    expect(minuteAt(46 * 14 + 5, 46)).toBe(14 * 60); // a little under 2 PM is 2 PM
    expect(minuteAt(46 * 14 + 20, 46)).toBe(14 * 60 + 30);
    expect(minuteAt(-10, 46)).toBe(0);
    expect(momentOf(at(24, 0), 14 * 60 + 30)).toEqual(at(24, 14, 30));
  });
});

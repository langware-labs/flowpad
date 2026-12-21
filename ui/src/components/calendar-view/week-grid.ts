/**
 * The Day and Week views' arithmetic: which days a view shows, where a row sits in its day, which rows share a
 * column side by side, and what moment a point on the grid stands for. No React, no DOM.
 */
import { dayOf } from './calendar-entries';

export type GridView = 'day' | 'week';
export const isGridView = (view: string): view is GridView => view === 'day' || view === 'week';
export const DAY_MINUTES = 1440;
/** A click or a drag lands on a quarter of an hour. */
export const STEP_MINUTES = 15;

const pad = (n: number) => String(n).padStart(2, '0');
/** A day as the address says it: `2026-12-24`, in the reader's own zone. */
export const dayKey = (day: Date): string => `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;

/** The day an address names (local midnight); `fallback` for none, or one that is not a date. */
export function parseDay(key: string | null | undefined, fallback: Date): Date {
  const [, y, m, d] = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key ?? '') ?? [];
  const day = y ? new Date(Number(y), Number(m) - 1, Number(d)) : null;
  return day && !Number.isNaN(day.getTime()) ? day : dayOf(fallback);
}

export const addDays = (day: Date, n: number): Date => new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);

/** The day a week starts on where `locale` is spoken (0 = Sunday); Sunday where the browser cannot say. */
export function firstWeekday(locale: string | undefined): number {
  try {
    const info = new Intl.Locale(locale ?? navigator.language) as Intl.Locale & {
      getWeekInfo?: () => { firstDay: number };
      weekInfo?: { firstDay: number };
    };
    const first = (info.getWeekInfo?.() ?? info.weekInfo)?.firstDay;
    return first ? first % 7 : 0;
  } catch {
    return 0;
  }
}

/** The days a view shows around `day`: itself, or its week from `weekStart` (0 = Sunday). */
export function daysOf(view: GridView, day: Date, weekStart = 0): Date[] {
  if (view === 'day') return [dayOf(day)];
  const first = addDays(day, -((day.getDay() - weekStart + 7) % 7));
  return Array.from({ length: 7 }, (_, i) => addDays(first, i));
}

/** The day `n` steps on: a day at a time in Day, a week at a time in Week. */
export const stepDay = (view: GridView, day: Date, n: number): Date => addDays(day, n * (view === 'day' ? 1 : 7));

/** The week of the year the shown days are in (ISO numbering, by the middle of the shown week). */
export function weekNumber(days: Date[]): number {
  const mid = days.length === 1 ? addDays(daysOf('week', days[0])[0], 3) : days[3];
  const thursday = addDays(mid, 3 - ((mid.getDay() + 6) % 7));
  const first = new Date(thursday.getFullYear(), 0, 4);
  const firstThursday = addDays(first, 3 - ((first.getDay() + 6) % 7));
  return 1 + Math.round((thursday.getTime() - firstThursday.getTime()) / (7 * 86_400_000));
}

export interface Placed<T> {
  row: T;
  /** Minutes from the day's midnight, and how long it shows for — cut to the day it is drawn on. */
  top: number;
  minutes: number;
  /** Rows at the same time share the column: this one is `lane` of `lanes`. */
  lane: number;
  lanes: number;
}

/** The rows of `day`, each at its minutes — one that runs past midnight is cut to the day — and, where rows are at
 *  the same time, side by side. */
export function placeDay<T extends { start: Date; end: Date }>(rows: T[], day: Date): Placed<T>[] {
  const opens = dayOf(day).getTime();
  const closes = addDays(day, 1).getTime();
  const placed = rows
    .filter((r) => r.start.getTime() < closes && Math.max(r.end.getTime(), r.start.getTime() + 1) > opens)
    .map((row) => {
      const top = Math.max(0, Math.round((row.start.getTime() - opens) / 60_000));
      const bottom = Math.min(DAY_MINUTES, Math.round((row.end.getTime() - opens) / 60_000));
      return { row, top, minutes: Math.max(bottom - top, STEP_MINUTES), lane: 0, lanes: 1 };
    })
    .sort((a, b) => a.top - b.top || a.minutes - b.minutes);
  // A run of rows that touch each other is one cluster; each takes the first lane free at its start.
  let cluster: Placed<T>[] = [];
  let clusterEnds = 0;
  const close = () => {
    const lanes = Math.max(0, ...cluster.map((p) => p.lane)) + 1;
    for (const p of cluster) p.lanes = lanes;
    cluster = [];
  };
  for (const p of placed) {
    if (cluster.length && p.top >= clusterEnds) close();
    const taken = new Set(cluster.filter((o) => o.top + o.minutes > p.top).map((o) => o.lane));
    while (taken.has(p.lane)) p.lane += 1;
    cluster.push(p);
    clusterEnds = Math.max(clusterEnds, p.top + p.minutes);
  }
  close();
  return placed;
}

/** The minute of the day a height on the grid stands for, on a quarter of an hour. */
export function minuteAt(y: number, hourHeight: number): number {
  const minute = Math.round(((y / hourHeight) * 60) / STEP_MINUTES) * STEP_MINUTES;
  return Math.min(DAY_MINUTES, Math.max(0, minute));
}

/** The minute of its day a moment is at. */
export const minuteOf = (at: Date): number => at.getHours() * 60 + at.getMinutes();

/** `minute` of `day` as a moment. */
export const momentOf = (day: Date, minute: number): Date =>
  new Date(day.getFullYear(), day.getMonth(), day.getDate(), 0, minute);

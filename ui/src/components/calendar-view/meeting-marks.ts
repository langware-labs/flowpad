/**
 * What the person did about a meeting on this computer: the reminders shown, snoozed or dismissed before it
 * starts, and "Dismiss" on one that is on now. Kept per event and start time, so a meeting that moves or repeats
 * starts clean. Nothing here answers an invitation or changes the calendar the event came from.
 */
import { useSyncExternalStore } from 'react';
import type { CalendarEntry } from './calendar-entries';

interface Mark {
  /** The reminder last shown: the first (from 15 minutes before) or the last (1 minute before). */
  shown?: 'first' | 'last';
  /** The first reminder comes back at this time. */
  snoozedUntil?: number;
  /** No more reminders for this meeting. */
  silenced?: boolean;
  /** Dismissed while on: it no longer shows as going on now. */
  cleared?: boolean;
  /** When the meeting ends: a mark is dropped a day after. */
  end: number;
}

const KEY = 'flowpad.meeting-marks';
export const SNOOZE_MS = 5 * 60_000;
const DAY_MS = 86_400_000;

const read = (): Record<string, Mark> => {
  try {
    const held = JSON.parse(localStorage.getItem(KEY) ?? '{}') as Record<string, Mark>;
    return Object.fromEntries(Object.entries(held).filter(([, mark]) => mark.end > Date.now() - DAY_MS));
  } catch {
    return {};
  }
};

let marks = read();
const listeners = new Set<() => void>();

export const markKey = (entry: Pick<CalendarEntry, 'id' | 'start'>): string => `${entry.id}@${entry.start.getTime()}`;

function set(entry: CalendarEntry, change: Partial<Mark>): void {
  const key = markKey(entry);
  marks = { ...marks, [key]: { ...marks[key], end: entry.end.getTime(), ...change } };
  try {
    localStorage.setItem(KEY, JSON.stringify(marks));
  } catch {
    // Storage that is full or off: the mark holds for this page.
  }
  listeners.forEach((tell) => tell());
}

/** The reminder to show now, given the one that is due: none once it was shown, silenced, or snoozed for later. */
export function owed(entry: CalendarEntry, last: boolean, now: Date): boolean {
  const mark = marks[markKey(entry)];
  if (!mark) return true;
  if (mark.silenced || mark.shown === 'last') return false;
  if (last || !mark.shown) return true;
  return mark.snoozedUntil !== undefined && now.getTime() >= mark.snoozedUntil;
}

export const markShown = (entry: CalendarEntry, last: boolean): void =>
  set(entry, { shown: last ? 'last' : 'first', snoozedUntil: undefined });
export const snooze = (entry: CalendarEntry, now: Date): void => set(entry, { snoozedUntil: now.getTime() + SNOOZE_MS });
export const silence = (entry: CalendarEntry): void => set(entry, { silenced: true });
/** "Dismiss" on a meeting that is on now. */
export const clearNow = (entry: CalendarEntry): void => set(entry, { cleared: true });
export const isCleared = (entry: CalendarEntry): boolean => !!marks[markKey(entry)]?.cleared;

/** The marks, for a component that draws by them: a new value on every change. */
export function useMeetingMarks(): unknown {
  return useSyncExternalStore(
    (tell) => {
      listeners.add(tell);
      return () => listeners.delete(tell);
    },
    () => marks,
  );
}

/** Tests only: start from nothing. */
export function resetMeetingMarks(): void {
  marks = {};
}

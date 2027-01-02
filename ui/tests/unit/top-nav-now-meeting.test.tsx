/** The meeting that is on now, in the top bar: a click opens it, and its X takes off that meeting alone. */
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { CalendarEntry } from '@src/components/calendar-view/calendar-entries';
import { isCleared, useMeetingMarks } from '@src/components/calendar-view/meeting-marks';
import { NowMeetingIndicator } from '@src/components/top-nav-bar/NowMeetingIndicator';

const NOW = new Date(2026, 11, 31, 15, 20);
const on = (id: string, minutes: number) =>
  ({ id, start: NOW, end: new Date(NOW.getTime() + minutes * 60_000), data: { title: id } }) as CalendarEntry;
const meetings = [on('Standup', 10), on('Review', 40)];

const openDock = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock }, currentDock: null }),
}));
vi.mock('@src/components/calendar-view/use-calendar', () => ({
  useMeetingsSoon: () => {
    useMeetingMarks();
    return { running: meetings.filter((m) => !isCleared(m)), now: NOW };
  },
}));

it('dismisses the meeting it names, then names the next, and is gone after the last', () => {
  render(<NowMeetingIndicator />);
  const pill = () => screen.queryByTestId('top-nav-now-meeting');
  const dismiss = () => fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(pill()?.textContent).toBe('Now:Standup· 10 min left+1');
  dismiss();
  expect(pill()?.textContent).toBe('Now:Review· 40 min left');
  dismiss();
  expect(pill()).toBeNull();
  expect(openDock).not.toHaveBeenCalled();
});

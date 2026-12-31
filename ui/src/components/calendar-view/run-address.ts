/** The calendar as the place a new automation was started from, and where it is shown once it is made. */
import { Trigger } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { toRun } from './calendar-entries';
import { FUTURE_DAYS } from './use-calendar';
import { dayKey, isGridView } from './week-grid';

/** The calendar page `back` (a dock url) names; null for any other page, or none. */
export function calendarBack(back: string | null | undefined): DockPointer | null {
  const page = back ? DockPointer.fromUrl(back) : null;
  return page?.viewType === ViewType.CALENDAR ? page : null;
}

/** `calendar` with the automation's next run open beside it, on that run's day; as it was when it has none to come. */
export async function onCalendar(calendar: DockPointer, triggerId: string): Promise<DockPointer> {
  const now = Date.now();
  const rows = await Trigger.occurrences(new Date(now), new Date(now + FUTURE_DAYS * 86_400_000));
  const found = rows.find((row) => row.trigger_id === triggerId);
  const next = found ? toRun(found) : null;
  if (!next) return calendar;
  const view = (calendar.options?.view ?? 'week') as 'week' | 'day' | 'upcoming' | 'past';
  return DockPointer.forCalendar(
    next.id,
    { view, date: isGridView(view) ? dayKey(next.start) : null, show: calendar.options?.show?.split(',') },
    calendar.layout,
  );
}

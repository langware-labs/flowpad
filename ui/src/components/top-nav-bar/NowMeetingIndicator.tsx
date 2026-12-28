import { useLingui } from '@lingui/react/macro';
import { minutesLeft } from '@src/components/calendar-view/calendar-entries';
import { useMeetingsToday } from '@src/components/calendar-view/use-calendar';
import { PageId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/**
 * "Now: <meeting> · 48 min left" in the top bar while one of the person's meetings is going on (the rail's Calendar
 * icon shows a red count for the same state). It names the first to end, and "+1" for each other one. A click opens
 * it in the calendar's Day view.
 */
export function NowMeetingIndicator() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { running, now } = useMeetingsToday({ enabled: currentDock?.page !== PageId.HUB });
  const [first, ...others] = running;
  if (!first) return null;
  const left = minutesLeft(first, now);
  return (
    <button
      type="button"
      data-testid="top-nav-now-meeting"
      onClick={() => navigation.openDock(DockPointer.forCalendar(first.id, { view: 'day' }))}
      title={t`Open the meeting in the calendar`}
      className="ms-2 inline-flex h-9 min-w-0 shrink-0 items-center gap-1.5 rounded-full border border-red-600 bg-red-600/20 px-3 text-sm text-foreground hover:bg-red-600/30"
    >
      <span className="size-[7px] shrink-0 rounded-full bg-red-600" aria-hidden />
      <span className="font-medium">{t`Now:`}</span>
      <span className="max-w-[180px] truncate" dir="auto">
        {first.data.title || t`Untitled event`}
      </span>
      <span className="text-muted-foreground">· {t`${left} min left`}</span>
      {others.length > 0 && <span className="font-medium">+{others.length}</span>}
    </button>
  );
}

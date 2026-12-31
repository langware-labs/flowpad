import { useLingui } from '@lingui/react/macro';
import { X } from 'lucide-react';
import { minutesLeft } from '@src/components/calendar-view/calendar-entries';
import { clearNow } from '@src/components/calendar-view/meeting-marks';
import { useMeetingsSoon } from '@src/components/calendar-view/use-calendar';
import { PageId } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/**
 * "Now: <meeting> · 48 min left" in the top bar while one of the person's meetings is going on (the rail's Calendar
 * icon shows a red count for the same state). It names the first to end, and "+1" for each other one. A click opens
 * it in the calendar's Day view; the X takes it off, as "Dismiss" on the event does.
 */
export function NowMeetingIndicator() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { running, now } = useMeetingsSoon({ enabled: currentDock?.page !== PageId.HUB });
  const [first, ...others] = running;
  if (!first) return null;
  const left = minutesLeft(first, now);
  return (
    <div className="ms-2 inline-flex h-9 min-w-0 shrink-0 items-center rounded-full border border-red-600 bg-red-600/20 text-sm text-foreground">
      <button
        type="button"
        data-testid="top-nav-now-meeting"
        onClick={() => navigation.openDock(DockPointer.forCalendar(first.id, { view: 'day' }))}
        title={t`Open the meeting in the calendar`}
        className="inline-flex h-full min-w-0 items-center gap-1.5 rounded-s-full pe-1.5 ps-3 hover:bg-red-600/30"
      >
        <span className="size-[7px] shrink-0 rounded-full bg-red-600" aria-hidden />
        <span className="font-medium">{t`Now:`}</span>
        <span className="max-w-[180px] truncate" dir="auto">
          {first.data.title || t`Untitled event`}
        </span>
        <span className="text-muted-foreground">· {t`${left} min left`}</span>
        {others.length > 0 && <span className="font-medium">+{others.length}</span>}
      </button>
      <button
        type="button"
        data-testid="top-nav-now-meeting-dismiss"
        onClick={() => clearNow(first)}
        aria-label={t`Dismiss`}
        title={t`Stop showing this meeting as on now`}
        className="inline-flex h-full items-center rounded-e-full pe-2.5 ps-1.5 text-muted-foreground hover:bg-red-600/30 hover:text-foreground"
      >
        <X className="size-4" />
      </button>
    </div>
  );
}

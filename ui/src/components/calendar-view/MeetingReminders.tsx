/**
 * The reminder before a meeting: a notification from 15 minutes before it starts, and again 1 minute before, with
 * Join (or Open), Snooze and Dismiss. Draws nothing itself. The one popup that is not a message arriving: an
 * exception the owner approved on 2026-12-29 (CLAUDE.md, "Notifications = message arrival only").
 */
import { useEffect } from 'react';
import { useLingui } from '@lingui/react/macro';
import { PageId, ViewType } from '@sdk';
import { openExternal } from '@src/lib/open-external';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { registerCommand } from '@src/notifications/command-registry';
import { notify } from '@src/notifications/notify';
import { desktopBanner } from '@src/notifications/renderDesktopNotification';
import { remindersDue, timeRange, type CalendarEntry } from './calendar-entries';
import { markKey, markShown, owed, silence, snooze, useMeetingMarks } from './meeting-marks';
import { useMeetingsSoon } from './use-calendar';
import { dayKey } from './week-grid';

/** The meetings a reminder is open for, by mark key: what its buttons act on. */
const reminded = new Map<string, CalendarEntry>();
const act = (fn: (entry: CalendarEntry) => void) => (args: Record<string, string | number | boolean>, ctx: { id: string }) => {
  const entry = reminded.get(String(args.key));
  if (entry) fn(entry);
  notify.dismiss(ctx.id);
};
registerCommand('meeting.join', (args, ctx) => {
  openExternal(String(args.url));
  notify.dismiss(ctx.id);
});
registerCommand('meeting.snooze', act((entry) => snooze(entry, new Date())));
registerCommand('meeting.silence', act(silence));

export function MeetingReminders() {
  const { t, i18n } = useLingui();
  const { currentDock } = useDockNavigation();
  const { entries, now } = useMeetingsSoon({ enabled: currentDock?.page !== PageId.HUB });
  const marks = useMeetingMarks();

  useEffect(() => {
    for (const { entry, minutes, last } of remindersDue(entries, now)) {
      if (!owed(entry, last, now)) continue;
      const key = markKey(entry);
      reminded.set(key, entry);
      markShown(entry, last);
      const title = entry.data.title || t`Untitled event`;
      const when = minutes === 1 ? t`In 1 minute` : t`In ${minutes} minutes`;
      const message = `${when} · ${timeRange(entry, i18n.locale)}`;
      const options = { view: 'day', date: dayKey(entry.start) } as const;
      const open = DockPointer.forCalendar(entry.id, options);
      notify({
        id: `meeting:${entry.id}`,
        level: 'info',
        icon: 'calendar-clock',
        title,
        message,
        durationMs: null,
        actions: [
          entry.data.join_url
            ? { label: t`Join`, command: 'meeting.join', args: { url: entry.data.join_url } }
            : { label: t`Open`, href: open.toUrl(window.location.pathname) },
          ...(last ? [] : [{ label: t`Snooze 5 min`, command: 'meeting.snooze', args: { key } }]),
        ],
        onDismiss: { label: '', command: 'meeting.silence', args: { key } },
      });
      // Flowpad behind another window: the same words as the system's own notification.
      if (!document.hasFocus()) desktopBanner(title, message, { view_type: ViewType.CALENDAR, pointer: entry.id, options });
    }
    // `marks`: a snooze that ran out, or a dismissal, changes what is owed.
  }, [entries, now, marks, t, i18n.locale]);

  return null;
}

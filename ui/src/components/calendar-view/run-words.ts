/** The words a run of an automation is said in on the calendar. */
import { useLingui } from '@lingui/react/macro';
import { isCleared, useMeetingMarks } from './meeting-marks';
import type { AutomationOccurrence } from '@sdk';
import { useAutomationWords } from '@src/components/automations/automation-words';
import { isReminder, isRunning, minutesLeft, type AutomationRun, type CalendarEntry } from './calendar-entries';

/** How often an automation runs, in the few words a row has room for ("Every day", "Every 10 min"). */
export function useHowOften(): (run: AutomationOccurrence) => string {
  const { t } = useLingui();
  const words = useAutomationWords();
  return (run) => words.howOften(run.when) || (run.all_day ? t`Several times a day` : '');
}

/** How a run ended, in a word — or that its automation is off; nothing for one still to come. */
export function useEnded(): (run: AutomationOccurrence) => string {
  const { t } = useLingui();
  return (run) => ({ done: t`Done`, failed: t`Failed`, running: t`Running`, upcoming: '', off: t`Off` })[run.status];
}

/** What a run comes from, for the end of its row: the session that set it, else how often it runs. */
export function useRunSource(): (run: AutomationOccurrence) => string {
  const { t } = useLingui();
  const howOften = useHowOften();
  return (run) => {
    if (run.reminds) return t`Reminder`;
    if (!run.session_type_id) return howOften(run);
    const session = run.session_name ?? '';
    return session ? t`Session · ${session}` : t`Session`;
  };
}

/** How many a day has: "3 automations", or "3 reminders". */
export function useRunCount(): (runs: AutomationRun[], count: number) => string {
  const { t } = useLingui();
  return (runs, count) => (isReminder(runs[0]) ? t`${count} reminders` : t`${count} automations`);
}

/** "Ends in 48 min" for a meeting going on at `now`; nothing for any other entry. */
export function useEndsIn(): (entry: CalendarEntry, now: Date) => string | undefined {
  const { t } = useLingui();
  useMeetingMarks();
  return (entry, now) => {
    if (!isRunning(entry, now) || isCleared(entry)) return undefined;
    const left = minutesLeft(entry, now);
    return t`Ends in ${left} min`;
  };
}

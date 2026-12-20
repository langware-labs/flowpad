/** The words a run of an automation is said in on the calendar. */
import { useLingui } from '@lingui/react/macro';
import type { AutomationOccurrence } from '@sdk';
import { formatter } from './calendar-entries';

/** How often an automation runs, in the few words a row has room for ("Every day", "Every 10 min"). */
export function useHowOften(): (run: AutomationOccurrence) => string {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  return (run) => {
    const when = run.when;
    switch (when?.preset) {
      case 'daily':
        return t`Every day`;
      case 'weekdays':
        return t`Weekdays`;
      case 'weekly': {
        // 4 Oct 2026 is a Sunday.
        const day = formatter(locale, { weekday: 'long' }).format(new Date(2026, 9, 4 + (when.weekday ?? 0)));
        return t`Every ${day}`;
      }
      case 'monthly':
        return t`Every month`;
      case 'every': {
        const seconds = when.interval_seconds ?? 0;
        if (seconds === 86_400) return t`Every day`;
        const hours = seconds / 3600;
        const minutes = Math.round(seconds / 60);
        if (seconds % 3600 === 0) return hours === 1 ? t`Every hour` : t`Every ${hours} hours`;
        return t`Every ${minutes} min`;
      }
      case 'once':
        return t`Once`;
      default:
        return run.all_day ? t`Several times a day` : '';
    }
  };
}

/** How a run ended, in a word; nothing for one still to come. */
export function useEnded(): (run: AutomationOccurrence) => string {
  const { t } = useLingui();
  return (run) => ({ done: t`Done`, failed: t`Failed`, running: t`Running`, upcoming: '' })[run.status];
}

/** What a run comes from, for the end of its row: the session that set it, else how often it runs. */
export function useRunSource(): (run: AutomationOccurrence) => string {
  const { t } = useLingui();
  const howOften = useHowOften();
  return (run) => {
    if (!run.session_type_id) return howOften(run);
    const session = run.session_name ?? '';
    return session ? t`Session · ${session}` : t`Session`;
  };
}

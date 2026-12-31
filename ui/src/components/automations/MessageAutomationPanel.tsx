/** The automation a message is from, beside that message: how this one ended, when it runs, and the way to change it. */
import { useLingui } from '@lingui/react/macro';
import type { AutomationMark } from '@sdk';
import { useOutcomeWords } from '@src/components/nano-app/AppStatusChip';
import { AutomationRunPanel } from '@src/components/calendar-view/AutomationRunPanel';
import { dayAndTime, formatter, toRun } from '@src/components/calendar-view/calendar-entries';
import { useAutomation, useAutomationRun } from '@src/hooks/automations/useAutomations';
import { useAutomationWords } from './automation-words';
import { localZone } from './time-zone';

/** `at`: when the message came. */
export function MessageAutomationPanel({ mark, at }: { mark: AutomationMark; at: string }) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  const words = useAutomationWords();
  const outcomes = useOutcomeWords();
  const { automation, data: all } = useAutomation(mark.trigger_id);
  const { data: run } = useAutomationRun(mark.run_id);

  const when = automation?.when;
  const schedule = when?.schedule;
  const often = words.howOften(schedule);
  const [hour, minute] = (schedule?.time ?? '').split(':').map(Number);
  // The calendar's words, with the reader's own clock; a time in another zone, or no time at all, is the list's sentence.
  const daily =
    often &&
    Number.isInteger(minute) &&
    schedule?.preset !== 'once' &&
    (schedule?.timezone ?? localZone()) === localZone();
  const time = daily ? formatter(locale, { timeStyle: 'short' }).format(new Date(2000, 0, 1, hour, minute)) : '';

  // A wait that ran out and a run that was missed did not run.
  const status = mark.status ?? 'done';
  const day = dayAndTime(new Date(at), new Date(), locale);
  // A wait listens to an event of Flowpad's own, which says nothing to a person.
  const started =
    mark.action === 'wait_reply'
      ? t`When a reply arrives`
      : daily
        ? t`${often} at ${time}`
        : when
          ? words.when(when)
          : '';
  const ended =
    status === 'missed'
      ? t`Did not run`
      : ['expired', 'cancelled'].includes(status)
        ? t`Ended · ${day}`
        : t`Ran · ${day}`;
  return (
    <AutomationRunPanel
      row={toRun({
        id: mark.run_id ?? mark.trigger_id,
        trigger_id: mark.trigger_id,
        name: automation?.name || mark.name,
        start: at,
        all_day: false,
        status: status === 'failed' ? 'failed' : 'done',
        runs: 1,
        run_id: mark.run_id,
        // The run's own words for it: `error` starts with the kind of the step ("run_script: …").
        error: run?.error && (run.wizard?.detail || run.error),
      })}
      message={{
        ended,
        outcome: outcomes[status] ?? status,
        when: started,
        gone: !!all && !automation,
      }}
    />
  );
}

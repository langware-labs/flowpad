/**
 * Everything the Automations screen SAYS, in the person's language.
 *
 * The backend answers structured parts (`WhenPart`, `ThenPart`, a run's status);
 * this turns them into words through lingui, so Hebrew and Arabic read as
 * naturally as English. `text` from the backend is only a fallback for a part
 * this file does not know yet.
 */
import { useLingui } from '@lingui/react/macro';
import { useMemo } from 'react';
import { localZone, onceParts, zoneLabel } from './time-zone';
import { PROMPT_WORKER, isMessagePattern, type AutomationActionKind, type AutomationKind, type AutomationRun, type AutomationSummary, type RunStatus, type ScheduleWhen, type ThenPart, type WhenPart } from '@sdk';

export interface AutomationWords {
  kind: (kind: AutomationKind) => string;
  kindPlural: (kind: AutomationKind) => string;
  /** One word: Schedule, Event, File, Agent. */
  kindShort: (kind: AutomationKind) => string;
  when: (when: WhenPart) => string;
  schedule: (schedule: ScheduleWhen) => string;
  /** A schedule in the few words a row has room for ("Every day", "Every 10 min", "Once"); nothing for one with no short form. */
  howOften: (schedule: ScheduleWhen | null | undefined) => string;
  then: (part: ThenPart) => string;
  status: (status: RunStatus) => string;
  /** How a rule ended — "Done", "Ended", "Cancelled" — and nothing while it still runs. */
  ended: (reason: AutomationSummary['ended_reason']) => string;
  /** What deleting a rule takes with it, for the confirmation. */
  deleteNote: (a: Pick<AutomationSummary, 'asset_ref'> | null | undefined) => string;
  why: (run: AutomationRun) => string;
  /** "today 09:00", "yesterday 18:12", "tomorrow 09:00", "Mon 12 Oct 09:00". `bareToday`: today is the time alone. */
  at: (iso: string | null | undefined, options?: { bareToday?: boolean }) => string;
  duration: (ms: number | null | undefined) => string;
  /** The message classifier's sentence: IF a message arrives THEN classify it. */
  classifier: { when: string; then: string; under: (root: string) => string };
}

/** A path as its last two parts ("…/docs/notes") — the full one is long and says less. */
export function shortPath(path: string): string {
  const parts = path.split('/').filter(Boolean);
  return parts.length > 2 ? `…/${parts.slice(-2).join('/')}` : path;
}

/** When it runs next, or null: a spent one-shot keeps its old `next_run`, so only a future one counts. */
export const nextRunOf = (a: Pick<AutomationSummary, 'enabled' | 'next_run'>): string | null =>
  a.enabled && a.next_run && new Date(a.next_run).getTime() > Date.now() ? a.next_run : null;

/** What an automation does, in the two words its messages start with ("Run script"). */
export function useActionWords(): Record<AutomationActionKind, string> {
  const { t } = useLingui();
  return {
    wait_reply: t`Wait for reply`,
    continue_session: t`Continue session`,
    run_agent: t`Run agent`,
    run_script: t`Run script`,
    start_workflow: t`Start workflow`,
    tag_messages: t`Tag messages`,
    report_usage: t`Report usage`,
    run_setup: t`Run setup`,
    notify: t`Notify`,
    mark_read: t`Mark as read`,
    archive: t`Archive`,
    find_pull_requests: t`Find pull request`,
    builtin_step: t`Built-in step`,
  };
}

const sameDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

export function useAutomationWords(): AutomationWords {
  const { t, i18n } = useLingui();
  return useMemo(() => {
    const locale = i18n.locale || undefined;
    const clock = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' });
    const dayName = (d: number) =>
      new Intl.DateTimeFormat(locale, { weekday: 'long' }).format(new Date(2026, 9, 4 + d)); // 4 Oct 2026 is a Sunday
    const longDay = new Intl.DateTimeFormat(locale, { weekday: 'short', day: 'numeric', month: 'short' });

    const every = (seconds: number) => {
      if (seconds % 86400 === 0) {
        const n = seconds / 86400;
        return n === 1 ? t`Every day` : t`Every ${n} days`;
      }
      if (seconds % 3600 === 0) {
        const n = seconds / 3600;
        return n === 1 ? t`Every hour` : t`Every ${n} hours`;
      }
      if (seconds % 60 === 0) {
        const n = seconds / 60;
        return n === 1 ? t`Every minute` : t`Every ${n} minutes`;
      }
      return t`Every ${seconds} seconds`;
    };

    const schedule = (s: ScheduleWhen): string => {
      const time = s.time ?? '';
      let text: string;
      switch (s.preset) {
        case 'daily':
          text = t`Every day at ${time}`;
          break;
        case 'weekdays':
          text = t`Every weekday at ${time}`;
          break;
        case 'weekly': {
          const day = dayName(s.weekday ?? 0);
          text = t`Every ${day} at ${time}`;
          break;
        }
        case 'monthly': {
          const day = s.month_day ?? 1;
          text = t`On day ${day} of each month at ${time}`;
          break;
        }
        case 'every':
          text = every(s.interval_seconds ?? 0);
          break;
        case 'once': {
          // The day and time as they were set (the zone's own clock), not the raw stored stamp.
          const { label: date, time } = onceParts(s.expr, locale);
          text = t`Once, on ${date} at ${time}`;
          break;
        }
        default: {
          const expr = s.expr;
          text = t`On the schedule ${expr}`;
        }
      }
      // The zone is said only when it is not this computer's — the same rule as the chip by the time.
      return s.timezone && s.timezone !== localZone() ? `${text} · ${zoneLabel(s.timezone)}` : text;
    };

    const howOften = (s: ScheduleWhen | null | undefined): string => {
      switch (s?.preset) {
        case 'daily':
          return t`Every day`;
        case 'weekdays':
          return t`Weekdays`;
        case 'weekly': {
          const day = dayName(s.weekday ?? 0);
          return t`Every ${day}`;
        }
        case 'monthly':
          return t`Every month`;
        case 'every': {
          const seconds = s.interval_seconds ?? 0;
          if (seconds === 86_400) return t`Every day`;
          const hours = seconds / 3600;
          const minutes = Math.round(seconds / 60);
          if (seconds % 3600 === 0) return hours === 1 ? t`Every hour` : t`Every ${hours} hours`;
          return t`Every ${minutes} min`;
        }
        case 'once':
          return t`Once`;
        default:
          return '';
      }
    };

    const when = (w: WhenPart): string => {
      if (w.kind === 'schedule' && w.schedule) return schedule(w.schedule);
      if (w.kind === 'event' && w.event) {
        if (isMessagePattern(w.event.pattern)) {
          // A tag rule names its tags by their last part ("stream_inbox.support.billing" reads "billing").
          const tags = (w.event.message_tags ?? []).map((tag) => tag.split('.').at(-1)).join(` ${t`or`} `);
          return tags ? t`When a message is tagged ${tags}` : t`When a message arrives`;
        }
        const what = w.event.title || w.event.pattern;
        return t`When ${what} happens`;
      }
      if (w.kind === 'file' && w.file) {
        const folder = shortPath(w.file.path);
        const what = w.file.glob ? t`${w.file.glob} in ${folder}` : folder;
        return t`When ${what} changes`;
      }
      if (w.kind === 'agent_hook') {
        const events = w.hook?.events?.join(', ') || t`anything`;
        return t`When an agent reports ${events}`;
      }
      return w.text;
    };

    const then = (p: ThenPart): string => {
      const name = p.target_name ?? '';
      switch (p.kind) {
        case 'run_agent': {
          const skill = p.skill ?? '';
          return skill ? t`run the ${skill} skill` : name ? t`run ${name}` : t`run an agent`;
        }
        case 'run_process':
          return name ? t`run process ${name} with prompt` : t`run a process with a prompt`;
        case 'open_wizard':
          return name ? t`open ${name}` : t`open a setup wizard`;
        case 'run_script':
          return name ? t`run the script ${name.split('/').pop()}` : t`run a script`;
        case 'notify':
          return name ? t`notify ${name}` : t`send a notification`;
        case 'workflow':
          return t`start the workflow ${name}`;
        case 'builtin_step':
          return t`run the built-in step ${name}`;
        case 'mark_read':
          return t`mark it as read`;
        case 'archive':
          return t`archive the conversation`;
        case 'find_pull_requests':
          return t`find the pull request it links to`;
        case 'nothing':
          return t`do nothing yet`;
        default:
          return p.text;
      }
    };

    const status = (s: RunStatus): string =>
      ({
        running: t`Running`,
        launched: t`Started`,
        succeeded: t`Succeeded`,
        failed: t`Failed`,
        skipped: t`Skipped`,
      })[s] ?? s;

    const skip = (code: string | null | undefined): string | null => {
      switch (code) {
        case 'storm':
          return t`Skipped: it fired too often in one minute`;
        case 'confirm_failed':
          return t`Skipped: the check before running found nothing`;
        case 'disabled':
          return t`Skipped: the automation was off`;
        case 'self_loop':
          return t`Skipped: it would have triggered itself`;
        case 'already_fired':
          return t`Skipped: it only runs once, and it already ran`;
        default:
          return null;
      }
    };

    const why = (run: AutomationRun): string => {
      const skipped = skip(run.reason_code);
      if (skipped) return skipped;
      let base: string;
      if (run.kind === 'schedule') base = t`Scheduled`;
      else if (run.kind === 'file' && run.changed_path) {
        const path = run.changed_path;
        const n = run.changes_total ?? 1;
        base = n > 1 ? t`${n} files changed, first ${path}` : t`A file changed: ${path}`;
      } else base = run.why; // an event's catalog title or an agent hook's name, from the backend
      return run.is_test ? t`Test run: ${base}` : base;
    };

    const at = (iso: string | null | undefined, options?: { bareToday?: boolean }): string => {
      if (!iso) return '';
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return iso;
      const now = new Date();
      const hhmm = clock.format(d);
      if (sameDay(d, now)) return options?.bareToday ? hhmm : t`today ${hhmm}`;
      const yesterday = new Date(now);
      yesterday.setDate(now.getDate() - 1);
      if (sameDay(d, yesterday)) return t`yesterday ${hhmm}`;
      const tomorrow = new Date(now);
      tomorrow.setDate(now.getDate() + 1);
      if (sameDay(d, tomorrow)) return t`tomorrow ${hhmm}`;
      const day = longDay.format(d);
      return `${day} ${hhmm}`;
    };

    const duration = (ms: number | null | undefined): string => {
      if (ms == null) return '';
      if (ms < 1000) return t`${ms} ms`;
      const s = Math.round(ms / 1000);
      if (s < 60) return t`${s}s`;
      const m = Math.floor(s / 60);
      const rest = s % 60;
      return t`${m}m ${rest}s`;
    };

    const kind = (k: AutomationKind): string =>
      ({
        schedule: t`On a schedule`,
        event: t`When something happens in Flowpad`,
        file: t`When a file changes`,
        agent_hook: t`When an agent does something`,
      })[k];

    const kindPlural = (k: AutomationKind): string =>
      ({
        schedule: t`On a schedule`,
        event: t`When something happens`,
        file: t`When a file changes`,
        agent_hook: t`When an agent does something`,
      })[k];

    const kindShort = (k: AutomationKind): string =>
      ({
        schedule: t`Schedule`,
        event: t`Event`,
        file: t`File`,
        agent_hook: t`Agent`,
      })[k];

    const classifier = {
      when: t`a message arrives`,
      then: t`classify it`,
      under: (root: string) => t`classify it under ${root}`,
    };

    const ended = (reason: AutomationSummary['ended_reason']): string =>
      reason === 'max_runs' ? t`Done` : reason === 'expired' ? t`Ended` : reason === 'cancelled' ? t`Cancelled` : '';
    const deleteNote: AutomationWords['deleteNote'] = (a) =>
      a?.asset_ref
        ? t`Its folder is removed too. Past runs stay in the history.`
        : t`Past runs stay in the history.`;
    return { kind, kindPlural, kindShort, when, schedule, howOften, then, status, ended, deleteNote, why, at, duration, classifier };
  }, [t, i18n.locale]);
}

/** What a step does. A bare prompt says it better than the worker it runs on. */
export const stepText = (words: AutomationWords, part: ThenPart): string =>
  part.target === PROMPT_WORKER && part.prompt && !part.skill ? part.prompt : words.then(part);

/** The full sentence for a list row: "Every weekday at 09:00 → run Chief of Staff". The message classifier
 *  has its own: "a message arrives → classify it". */
export function sentenceOf(
  words: AutomationWords,
  when: WhenPart,
  then: ThenPart[],
  classifier = false,
): { when: string; then: string } {
  if (classifier) return { when: words.classifier.when, then: words.classifier.then };
  return { when: words.when(when), then: then.map(words.then).join(', ') };
}

/** What a list row is found by: its name, what it says, whose it is, and what its steps are told. */
export function searchTextOf(words: AutomationWords, a: AutomationSummary): string {
  const { when, then } = sentenceOf(words, a.when, a.then, a.classifier);
  const steps = a.then.flatMap((part) => [part.target_name, part.prompt]);
  return [a.name, a.description, when, then, a.parent_name, ...steps].filter(Boolean).join('\n');
}

/** The sentence on one line: "Every weekday at 09:00 → run Chief of Staff". */
export function sentenceText(words: AutomationWords, when: WhenPart, then: ThenPart[]): string {
  const s = sentenceOf(words, when, then);
  return `${s.when} → ${s.then}`;
}

/** Calendar entries listed by day — the Calendar page's list, and a calendar source's own page. */
import { memo, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Repeat, Zap } from 'lucide-react';
import type { AutomationOccurrence, DataDriver } from '@sdk';
import { cn } from '@src/lib/utils';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import {
  byDay,
  dayOf,
  formatter,
  isRun,
  othersOn,
  timeRange,
  waitsForAnswer,
  type AutomationRun,
  type CalendarEntry,
  type CalendarRow,
} from './calendar-entries';

interface Props {
  entries: CalendarRow[];
  now: Date;
  past: boolean;
  /** The driver an entry came through: its icon. */
  specOf: (entry: CalendarEntry) => DataDriver | undefined;
  selectedId?: string | null;
  /** Stable, or every row draws again. */
  onOpen: (entry: CalendarRow) => void;
}

export function CalendarEntryList({ entries, now, past, specOf, selectedId, onOpen }: Props) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  const days = useMemo(() => byDay(entries, now, past), [entries, now, past]);

  const dayLabel = (day: Date): string => {
    const today = dayOf(now);
    const away = Math.round((day.getTime() - today.getTime()) / 86_400_000);
    const date = formatter(locale, {
      weekday: 'long',
      month: 'long',
      day: 'numeric',
      ...(day.getFullYear() === today.getFullYear() ? {} : { year: 'numeric' }),
    }).format(day);
    if (away === 0) return t`Today · ${date}`;
    if (away === 1) return t`Tomorrow · ${date}`;
    if (away === -1) return t`Yesterday · ${date}`;
    return date;
  };

  return (
    <>
      {days.map(({ day, entries: listed }) => {
        const label = dayLabel(day);
        return (
          <section key={day.getTime()} aria-label={label} data-testid="calendar-day">
            <h3 className="sticky top-0 z-10 flex h-8 items-center border-b border-border/40 bg-background px-3 text-xs font-medium text-muted-foreground">
              {label}
            </h3>
            {listed.map((entry) =>
              isRun(entry) ? (
                <RunRow
                  key={entry.id}
                  row={entry}
                  locale={locale}
                  selected={entry.id === selectedId}
                  narrow={!!selectedId}
                  onOpen={onOpen}
                />
              ) : (
                <EntryRow
                  key={entry.id}
                  entry={entry}
                  spec={specOf(entry)}
                  locale={locale}
                  selected={entry.id === selectedId}
                  narrow={!!selectedId}
                  onOpen={onOpen}
                />
              ),
            )}
          </section>
        );
      })}
    </>
  );
}

const ROW =
  'flex h-9 w-full items-center gap-3 border-b border-border/40 px-3 text-start text-sm transition-colors hover:bg-accent/40 ' +
  'focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring';
const ROW_TIME = 'w-44 shrink-0 truncate tabular-nums text-muted-foreground max-md:w-32 max-md:text-xs';
const ROW_CHIP = 'inline-flex shrink-0 items-center rounded border px-1 text-[10px] font-semibold';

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

/** One run of an automation: when, its name, how often it runs — and how it ended, once it ran. */
const RunRow = memo(function RunRow({
  row,
  locale,
  selected,
  narrow,
  onOpen,
}: {
  row: AutomationRun;
  locale: string | undefined;
  selected: boolean;
  narrow: boolean;
  onOpen: (row: CalendarRow) => void;
}) {
  const { t } = useLingui();
  const howOften = useHowOften();
  const { run } = row;
  // A callback a session set for itself says which session; anything else, how often it runs.
  const session = run.session_name ?? '';
  const last = !run.session_type_id ? howOften(run) : session ? t`Session · ${session}` : t`Session`;
  const ended = { done: t`Done`, failed: t`Failed`, running: t`Running`, upcoming: '' }[run.status];
  return (
    <button
      type="button"
      onClick={() => onOpen(row)}
      aria-current={selected || undefined}
      className={cn(ROW, selected ? 'bg-primary/10' : 'bg-muted/20')}
      data-testid="calendar-run-row"
      data-entry={row.id}
      data-status={run.status}
    >
      <Zap className="size-3.5 shrink-0 text-muted-foreground" aria-label={t`Automation`} />
      <span className={ROW_TIME}>{run.all_day ? t`All day` : timeRange(row, locale)}</span>
      <span className="flex min-w-0 flex-1 items-center gap-2">
        <span dir="auto" className="truncate text-foreground">
          {run.name || t`Untitled automation`}
        </span>
        {run.when && run.when.preset !== 'once' && (
          <Repeat className="size-3.5 shrink-0 text-muted-foreground" aria-label={t`Repeats`} />
        )}
        {ended && (
          <span
            className={cn(
              ROW_CHIP,
              run.status === 'failed'
                ? 'border-destructive bg-destructive/10 text-foreground'
                : 'border-border text-muted-foreground',
            )}
            data-testid="calendar-run-chip"
          >
            {ended}
          </span>
        )}
      </span>
      <span
        dir="auto"
        className={cn('shrink-0 truncate text-muted-foreground max-md:hidden', narrow ? 'w-[130px]' : 'w-[220px]')}
      >
        {last}
      </span>
    </button>
  );
});

const EntryRow = memo(function EntryRow({
  entry,
  spec,
  locale,
  selected,
  narrow,
  onOpen,
}: {
  entry: CalendarEntry;
  spec: DataDriver | undefined;
  locale: string | undefined;
  selected: boolean;
  /** An entry is open beside the list, which leaves every row less room. */
  narrow: boolean;
  onOpen: (entry: CalendarRow) => void;
}) {
  const { t } = useLingui();
  const { data } = entry;
  const { Base, Badge } = sourceGlyphs(spec, '');
  const cancelled = data.status === 'cancelled';
  const answer = { maybe: t`Maybe`, declined: t`Declined`, none: t`Not answered`, accepted: '' };
  const chip = cancelled ? t`Cancelled` : data.my_answer ? answer[data.my_answer] : '';
  const waits = waitsForAnswer(entry);
  return (
    <button
      type="button"
      onClick={() => onOpen(entry)}
      aria-current={selected || undefined}
      className={cn(ROW, selected ? 'bg-primary/10' : 'bg-muted/20', cancelled && 'opacity-60')}
      data-testid="calendar-entry-row"
      data-entry={entry.id}
      data-status={data.status}
    >
      <IconWithBadge Base={Base} Badge={Badge} className="size-3.5 shrink-0" />
      <span className={ROW_TIME}>{data.all_day ? t`All day` : timeRange(entry, locale)}</span>
      <span className="flex min-w-0 flex-1 items-center gap-2">
        <span dir="auto" className={cn('truncate text-foreground', cancelled && 'line-through')}>
          {data.title || t`Untitled event`}
        </span>
        {data.series && <Repeat className="size-3.5 shrink-0 text-muted-foreground" aria-label={t`Repeats`} />}
        {chip && (
          <span
            className={cn(
              ROW_CHIP,
              waits
                ? 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400'
                : 'border-border text-muted-foreground',
            )}
            data-testid="calendar-entry-chip"
          >
            {chip}
          </span>
        )}
      </span>
      <span
        dir="auto"
        className={cn('shrink-0 truncate text-muted-foreground max-md:hidden', narrow ? 'w-[130px]' : 'w-[220px]')}
      >
        {othersOn(data)}
      </span>
    </button>
  );
});

/** Calendar entries listed by day — the Calendar page's list, and a calendar source's own page. */
import { memo, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronDown, Repeat, Zap } from 'lucide-react';
import type { DataDriver } from '@sdk';
import { useEnded, useHowOften } from './run-words';
import { cn } from '@src/lib/utils';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import {
  ROW as LIST_ROW,
  ROW_END as LIST_ROW_END,
  ROW_NAME as LIST_ROW_NAME,
} from '@src/components/terminal/interactive-terminal/ProcessSourceChips';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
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
        const runs = listed.filter(isRun);
        return (
          <section key={day.getTime()} aria-label={label} data-testid="calendar-day">
            <h3 className="sticky top-0 z-10 flex h-8 items-center border-b border-border/40 bg-background px-3 text-xs font-medium text-muted-foreground">
              {label}
            </h3>
            {/* A day's automations are ONE row that lists them; a single one is its own row. */}
            {runs.length > 1 && (
              <RunsRow runs={runs} locale={locale} selectedId={selectedId} narrow={!!selectedId} onOpen={onOpen} />
            )}
            {listed.map((entry) =>
              isRun(entry) ? (
                runs.length === 1 && (
                  <RunRow
                    key={entry.id}
                    row={entry}
                    locale={locale}
                    selected={entry.id === selectedId}
                    narrow={!!selectedId}
                    onOpen={onOpen}
                  />
                )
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

/** A day's automations as one row: how many, and how many failed. A click lists them — the list a session's
 *  toolbar shows its callbacks in — and a row of that list opens its run. */
const RunsRow = memo(function RunsRow({
  runs,
  locale,
  selectedId,
  narrow,
  onOpen,
}: {
  runs: AutomationRun[];
  locale: string | undefined;
  selectedId?: string | null;
  narrow: boolean;
  onOpen: (row: CalendarRow) => void;
}) {
  const { t } = useLingui();
  const howOften = useHowOften();
  const ended = useEnded();
  const count = runs.length;
  const failed = runs.filter((r) => r.run.status === 'failed').length;
  const selected = runs.some((r) => r.id === selectedId);
  const names = [...new Set(runs.map((r) => r.run.name).filter(Boolean))].join(', ');
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-current={selected || undefined}
          className={cn(ROW, 'data-[state=open]:bg-accent/40', selected ? 'bg-primary/10' : 'bg-muted/20')}
          data-testid="calendar-runs-row"
        >
          <Zap className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
          <span className={ROW_TIME} />
          <span className="flex min-w-0 flex-1 items-center gap-2">
            <span
              className="truncate text-foreground"
              data-testid="calendar-runs-count"
            >{t`${count} automations`}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            {failed > 0 && (
              <span
                className={cn(ROW_CHIP, 'border-destructive bg-destructive/10 text-foreground')}
                data-testid="calendar-runs-failed"
              >
                {t`${failed} failed`}
              </span>
            )}
          </span>
          <span
            dir="auto"
            className={cn('shrink-0 truncate text-muted-foreground max-md:hidden', narrow ? 'w-[130px]' : 'w-[220px]')}
          >
            {names}
          </span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className="flex max-h-[60vh] w-[32rem] max-w-[90vw] flex-col items-stretch gap-0.5 overflow-y-auto p-1.5"
        data-testid="calendar-runs-list"
      >
        {runs.map((row) => {
          const { run } = row;
          const how = ended(run);
          return (
            <DropdownMenuItem
              key={row.id}
              onSelect={() => onOpen(row)}
              className={cn(LIST_ROW, row.id === selectedId && 'bg-primary/10')}
              data-testid="calendar-run-row"
              data-entry={row.id}
              data-status={run.status}
            >
              <span className="w-16 shrink-0 tabular-nums text-muted-foreground">
                {run.all_day ? t`All day` : timeRange(row, locale)}
              </span>
              <span dir="auto" className={LIST_ROW_NAME}>
                {run.name || t`Untitled automation`}
              </span>
              {how ? (
                <span
                  className={cn(
                    ROW_CHIP,
                    run.status === 'failed'
                      ? 'border-destructive bg-destructive/10 text-foreground'
                      : 'border-border text-muted-foreground',
                  )}
                  data-testid="calendar-run-chip"
                >
                  {how}
                </span>
              ) : (
                <span className={LIST_ROW_END}>
                  {run.session_type_id ? run.session_name || t`Session` : howOften(run)}
                </span>
              )}
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
});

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
  const ended = useEnded()(run);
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

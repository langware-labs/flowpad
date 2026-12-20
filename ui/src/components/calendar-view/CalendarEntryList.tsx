/** Calendar entries listed by day — the Calendar page's list, and a calendar source's own page. */
import { memo, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronDown, Repeat, Zap } from 'lucide-react';
import type { DataDriver } from '@sdk';
import { useEnded, useRunSource } from './run-words';
import { cn } from '@src/lib/utils';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { MENU_LIST, MENU_ROW, MENU_ROW_END, MENU_ROW_NAME } from '@src/components/ui/menu-list';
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
      {days.map(({ day, entries: listed, runs }) => {
        const label = dayLabel(day);
        // A day's automations are ONE row that lists them; a single one is its own row, at its time.
        const fold = runs.length > 1;
        return (
          <section key={day.getTime()} aria-label={label} data-testid="calendar-day">
            <h3 className="sticky top-0 z-10 flex h-8 items-center border-b border-border/40 bg-background px-3 text-xs font-medium text-muted-foreground">
              {label}
            </h3>
            {fold && (
              <RunsRow
                runs={runs}
                locale={locale}
                // Only the day that holds the open run hears which one it is: the others do not draw again.
                selectedId={runs.some((r) => r.id === selectedId) ? selectedId : null}
                narrow={!!selectedId}
                onOpen={onOpen}
              />
            )}
            {listed.map((entry) =>
              isRun(entry) ? (
                fold ? null : (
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
const CHIP_FAILED = 'border-destructive bg-destructive/10 text-foreground';
/** The quiet words at the end of a row; an entry open beside the list leaves them less room. */
const rowEnd = (narrow: boolean) =>
  cn('shrink-0 truncate text-muted-foreground max-md:hidden', narrow ? 'w-[130px]' : 'w-[220px]');

/** How a run ended, as its chip; nothing for one still to come. */
function RunChip({ run }: { run: AutomationRun['run'] }) {
  const ended = useEnded()(run);
  if (!ended) return null;
  return (
    <span
      className={cn(ROW_CHIP, run.status === 'failed' ? CHIP_FAILED : 'border-border text-muted-foreground')}
      data-testid="calendar-run-chip"
    >
      {ended}
    </span>
  );
}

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
  /** The open run, when it is one of these. */
  selectedId?: string | null;
  narrow: boolean;
  onOpen: (row: CalendarRow) => void;
}) {
  const { t } = useLingui();
  const count = runs.length;
  const failed = runs.filter((r) => r.run.status === 'failed').length;
  const names = [...new Set(runs.map((r) => r.run.name).filter(Boolean))].join(', ');
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-current={!!selectedId || undefined}
          className={cn(ROW, 'data-[state=open]:bg-accent/40', selectedId ? 'bg-primary/10' : 'bg-muted/20')}
          data-testid="calendar-runs-row"
        >
          <Zap className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
          {/* No time of its own: the column stays, so the words line up with the titles under them. */}
          <span className={ROW_TIME} />
          <span className="flex min-w-0 flex-1 items-center gap-2">
            <span
              className="truncate text-foreground"
              data-testid="calendar-runs-count"
            >{t`${count} automations`}</span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            {failed > 0 && (
              <span className={cn(ROW_CHIP, CHIP_FAILED)} data-testid="calendar-runs-failed">
                {t`${failed} failed`}
              </span>
            )}
          </span>
          <span dir="auto" className={rowEnd(narrow)}>
            {names}
          </span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={cn(MENU_LIST, 'max-h-[60vh] w-[32rem] max-w-[90vw] overflow-y-auto')}
        data-testid="calendar-runs-list"
      >
        <RunsList runs={runs} locale={locale} selectedId={selectedId} onOpen={onOpen} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
});

/** The runs of a day, one a line: when, its name, and how it ended — or, still to come, what it comes from.
 *  Its own component, so nothing of it is worked out while the list is closed. */
function RunsList({
  runs,
  locale,
  selectedId,
  onOpen,
}: {
  runs: AutomationRun[];
  locale: string | undefined;
  selectedId?: string | null;
  onOpen: (row: CalendarRow) => void;
}) {
  const { t } = useLingui();
  const source = useRunSource();
  return runs.map((row) => (
    <DropdownMenuItem
      key={row.id}
      onSelect={() => onOpen(row)}
      className={cn(MENU_ROW, row.id === selectedId && 'bg-primary/10')}
      data-testid="calendar-run-row"
      data-entry={row.id}
      data-status={row.run.status}
    >
      <span className="w-16 shrink-0 tabular-nums text-muted-foreground">
        {row.run.all_day ? t`All day` : timeRange(row, locale)}
      </span>
      <span dir="auto" className={MENU_ROW_NAME}>
        {row.run.name || t`Untitled automation`}
      </span>
      {row.run.status === 'upcoming' ? (
        <span className={MENU_ROW_END}>{source(row.run)}</span>
      ) : (
        <RunChip run={row.run} />
      )}
    </DropdownMenuItem>
  ));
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
  const last = useRunSource()(row.run);
  const { run } = row;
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
        <RunChip run={run} />
      </span>
      <span dir="auto" className={rowEnd(narrow)}>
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
      <span dir="auto" className={rowEnd(narrow)}>
        {othersOn(data)}
      </span>
    </button>
  );
});

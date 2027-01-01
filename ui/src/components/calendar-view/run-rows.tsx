/** The runs of automations as the calendar draws them: a run's chip, and a day's runs as a list that opens from
 *  whatever stands for them — the day's row on the list, the day's chip on the grid. */
import type { ReactElement } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AlarmClock, Zap } from 'lucide-react';
import { cn } from '@src/lib/utils';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { MENU_LIST, MENU_ROW, MENU_ROW_END, MENU_ROW_NAME } from '@src/components/ui/menu-list';
import { isReminder, timeRange, type AutomationRun, type CalendarRow } from './calendar-entries';
import { useEnded, useRunSource } from './run-words';

export const ROW_CHIP = 'inline-flex shrink-0 items-center rounded border px-1 text-[10px] font-semibold';
export const CHIP_FAILED = 'border-destructive bg-destructive/10 text-foreground';
/** A row of an automation that is off: dimmed as its line on the Automations list is. */
export const ROW_OFF = 'opacity-70';
/** What stands for it: an automation's bolt, or the clock "Remind me" has everywhere. */
export const runIcon = (row: AutomationRun) => (isReminder(row) ? AlarmClock : Zap);
export const isOff = (row: AutomationRun) => row.run.status === 'off';
/** A day's runs counted: the ones that run (`count`), how many of those failed, and the ones that are off. */
export function tally(runs: AutomationRun[]): { count: number; failed: number; off: number } {
  const off = runs.filter(isOff).length;
  return { count: runs.length - off, failed: runs.filter((r) => r.run.status === 'failed').length, off };
}

/** The mark of a meeting going on now, the same in the grid, the lists and on the phone. */
export function NowChip({ className }: { className?: string }) {
  const { t } = useLingui();
  return (
    <span
      className={cn(
        'inline-flex h-4 shrink-0 items-center gap-[3px] rounded-full bg-red-600 px-1.5 text-[9px] font-bold leading-none text-white',
        className,
      )}
      data-testid="calendar-now-chip"
    >
      <span className="size-[5px] rounded-full bg-white" aria-hidden />
      {t`Now`}
    </span>
  );
}

/** How a run ended — or that its automation is off — as its chip; nothing for one still to come. */
export function RunChip({ run }: { run: AutomationRun['run'] }) {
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

/** A day's runs behind `children` (the one thing pressed to see them): a click lists them — the list a session's
 *  toolbar shows its callbacks in — and a line of that list opens its run. */
export function RunsMenu({
  runs,
  locale,
  selectedId,
  onOpen,
  children,
}: {
  runs: AutomationRun[];
  locale: string | undefined;
  /** The open run, when it is one of these. */
  selectedId?: string | null;
  onOpen: (row: CalendarRow) => void;
  children: ReactElement;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>{children}</DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={cn(MENU_LIST, 'max-h-[60vh] w-[32rem] max-w-[90vw] overflow-y-auto')}
        data-testid="calendar-runs-list"
      >
        <RunsList runs={runs} locale={locale} selectedId={selectedId} onOpen={onOpen} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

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
      className={cn(MENU_ROW, row.id === selectedId && 'bg-primary/10', isOff(row) && ROW_OFF)}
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

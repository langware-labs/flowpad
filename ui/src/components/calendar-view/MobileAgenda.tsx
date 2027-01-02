import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { cn } from '@src/lib/utils';
import {
  byDay,
  formatter,
  isReminder,
  isRun,
  othersOn,
  waitsForAnswer,
  type CalendarRow,
} from './calendar-entries';
import { addDays, dayKey, daysOf, isGridView, stepDay, type GridView } from './week-grid';
import { isOff, NowChip, ROW_OFF } from './run-rows';
import { useEndsIn } from './run-words';
import { FUTURE_DAYS, PAST_DAYS, useNow } from './use-calendar';

type View = GridView | 'upcoming' | 'past';

interface Props {
  view: View;
  rows: CalendarRow[];
  today: Date;
  day: Date;
  weekStart: number;
  onShow: (view: View, day: Date) => void;
  onOpen: (entry: CalendarRow) => void;
}

/** Keep the URL's day and week, but list the events instead of squeezing a time grid onto a phone. */
export function MobileAgenda({ view, rows, today, day, weekStart, onShow, onOpen }: Props) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  const now = useNow();
  const endsIn = useEndsIn();
  const time = formatter(locale, { hour: 'numeric', minute: '2-digit' });
  const weekday = formatter(locale, { weekday: 'short' });
  const date = formatter(locale, { weekday: 'short', day: 'numeric', month: 'short' });
  const week = daysOf('week', day, weekStart);
  const first = addDays(today, -PAST_DAYS);
  const last = addDays(today, FUTURE_DAYS);
  const tomorrow = addDays(today, 1);
  const inRange = (d: Date) => d >= first && d <= last;
  const days = isGridView(view)
    ? daysOf(view, day, weekStart).filter(inRange).map((d) => {
        const end = addDays(d, 1);
        // A multi-day event belongs to each day it overlaps. Midnight is the exclusive end.
        const here = rows.filter((row) => row.start < end && (row.start >= d || row.end > d));
        return { day: d, entries: byDay(here, d, false)[0]?.entries ?? [] };
      })
    : byDay(rows, today, view === 'past');
  const step = (n: number) => {
    if (!isGridView(view)) return null;
    const target = stepDay(view, day, n);
    const Icon = n < 0 ? ChevronLeft : ChevronRight;
    return (
      <button
        className="grid size-11 place-items-center rounded-full active:bg-muted disabled:opacity-30"
        disabled={!inRange(target)}
        aria-label={n < 0 ? t`Previous` : t`Next`}
        onClick={() => onShow(view, target)}
      >
        <Icon className="size-5 rtl:-scale-x-100" />
      </button>
    );
  };

  return (
    <div className="mobile-list" data-testid="mobile-agenda">
      <SegmentedControl<View>
        options={[['day', t`Day`], ['week', t`Week`], ['upcoming', t`Upcoming`]]}
        value={view}
        onChange={(next) => onShow(next, day)}
        testId="calendar-tab"
        ariaLabel={t`Calendar view`}
        className="mobile-segments"
      />
      {isGridView(view) && (
        <div className="mt-2 flex items-center justify-between">
          <h3 className="flex-1 font-semibold">
            {view === 'week'
              ? formatter(locale, { month: 'short', day: 'numeric' }).formatRange(week[0], week[6])
              : formatter(locale, { month: 'long', year: 'numeric' }).format(day)}
          </h3>
          {day.getTime() !== today.getTime() && (
            <button className="h-11 px-1 text-sm text-brand-text" onClick={() => onShow('day', today)}>
              <Trans>Today</Trans>
            </button>
          )}
          {step(-1)}
          {step(1)}
        </div>
      )}
      {view === 'day' && (
        <div className="grid grid-cols-7 gap-0.5" data-testid="calendar-week-strip">
          {week.map((d) => (
            <button
              key={dayKey(d)}
              onClick={() => onShow('day', d)}
              aria-label={date.format(d)}
              aria-current={d.getTime() === day.getTime() ? 'date' : undefined}
              disabled={!inRange(d)}
              className={cn(
                'flex flex-col items-center gap-1 rounded-xl py-2 text-xs disabled:opacity-40',
                +d === +day && 'bg-primary text-primary-foreground',
              )}
            >
              <span className="w-full truncate opacity-80">{weekday.format(d)}</span>
              <span className="text-base font-semibold">{d.getDate()}</span>
            </button>
          ))}
        </div>
      )}
      {days.map(({ day: d, entries }) => (
        <section key={dayKey(d)} data-testid="calendar-day" className="mt-5">
          <button className="min-h-11 text-sm font-semibold text-muted-foreground" disabled={view === 'day'} onClick={() => onShow('day', d)}>
            {+d === +today ? t`Today · ${date.format(d)}` : +d === +tomorrow ? t`Tomorrow · ${date.format(d)}` : date.format(d)}
          </button>
          {!entries.length && <p className="mobile-subtitle"><Trans>No meetings</Trans></p>}
          {entries.map((entry) => {
            const run = isRun(entry);
            const allDay = run ? entry.run.all_day : entry.data.all_day;
            const title = run ? entry.run.name : entry.data.title;
            const pending = !run && waitsForAnswer(entry);
            const ends = run ? undefined : endsIn(entry, now);
            const off = run && isOff(entry);
            const note = run ? (isReminder(entry) ? t`Reminder` : off ? t`Automation · Off` : t`Automation`) : [
              ends,
              othersOn(entry.data) || entry.data.location || entry.data.text,
              pending && t`Please respond`,
              entry.data.status === 'cancelled' && t`Cancelled`,
            ].filter(Boolean).join(' · ');
            return (
              <button
                key={entry.id}
                onClick={() => onOpen(entry)}
                data-entry={entry.id}
                data-testid={run ? 'calendar-run-row' : 'calendar-entry-row'}
                className={cn('mb-3 flex w-full items-start gap-3 text-start', off && ROW_OFF)}
              >
                <span className="w-[4.5rem] shrink-0 pt-1 text-sm font-medium tabular-nums">
                  {allDay ? t`All day` : time.format(entry.start)}
                  {!allDay && +entry.end !== +entry.start && <span className="mobile-subtitle block">{time.format(entry.end)}</span>}
                </span>
                <span className={cn(
                  'min-w-0 flex-1 rounded-xl border-s-[3px] p-3',
                  run ? 'border-amber-500 bg-amber-500/10' : ends ? 'border-red-600 bg-red-600/15' : pending ? 'border-primary bg-primary/10' : 'border-teal-500 bg-teal-500/10',
                )}>
                  <span className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate font-semibold" dir="auto">{title || t`Untitled event`}</span>
                    {ends && <NowChip />}
                  </span>
                  {note && <span className="mobile-subtitle block truncate" dir="auto">{note}</span>}
                </span>
              </button>
            );
          })}
        </section>
      ))}
      {!days.length && <p className="mobile-subtitle mt-6 text-center" data-testid="calendar-empty">
        {view === 'past' ? t`No past entries` : t`Nothing coming up`}
      </p>}
    </div>
  );
}

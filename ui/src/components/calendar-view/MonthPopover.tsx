/** The month, to go to a date: it opens from the dates in the grid's bar. The shown days are tinted, today is filled. */
import { useState, type ReactElement } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { cn } from '@src/lib/utils';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { formatter } from './calendar-entries';
import { addDays, dayKey, daysOf } from './week-grid';

const monthOf = (day: Date) => new Date(day.getFullYear(), day.getMonth(), 1);

interface Props {
  /** The days on the grid now. */
  shown: Date[];
  today: Date;
  /** The first and the last day the calendar holds: a date outside them cannot be picked. */
  min: Date;
  max: Date;
  weekStart: number;
  locale: string | undefined;
  onPick: (day: Date) => void;
  children: ReactElement;
}

export function MonthPopover({ shown, today, min, max, weekStart, locale, onPick, children }: Props) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  // The month being looked at: the shown one each time it opens.
  const [month, setMonth] = useState(() => monthOf(shown[0]));
  const first = daysOf('week', month, weekStart)[0];
  const weeks = Array.from({ length: 6 }, (_, w) => daysOf('week', addDays(first, w * 7), weekStart)).filter(
    (week, w) => w === 0 || week[0].getMonth() === month.getMonth(),
  );
  const shownKeys = new Set(shown.map(dayKey));
  const [todayKey, firstKey, lastKey] = [today, shown[0], shown[shown.length - 1]].map(dayKey);
  const move = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const arrow = 'grid size-6 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground';
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (next) setMonth(monthOf(shown[0]));
        setOpen(next);
      }}
    >
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent align="start" className="w-[252px] p-3" data-testid="calendar-month">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-sm font-medium">
            {formatter(locale, { month: 'long', year: 'numeric' }).format(month)}
          </span>
          <span className="flex gap-1">
            <button
              type="button"
              className={arrow}
              onClick={() => move(-1)}
              title={t`Previous month`}
              aria-label={t`Previous month`}
            >
              <ChevronLeft className="size-4 rtl:rotate-180" />
            </button>
            <button
              type="button"
              className={arrow}
              onClick={() => move(1)}
              title={t`Next month`}
              aria-label={t`Next month`}
            >
              <ChevronRight className="size-4 rtl:rotate-180" />
            </button>
          </span>
        </div>
        <div className="grid grid-cols-7 gap-y-0.5 text-center text-xs">
          {weeks[0].map((day) => (
            <span key={day.getDay()} className="py-1 text-[10px] font-medium text-muted-foreground">
              {formatter(locale, { weekday: 'narrow' }).format(day)}
            </span>
          ))}
          {weeks.flat().map((day, i) => {
            const key = dayKey(day);
            const isShown = shownKeys.has(key);
            const isToday = key === todayKey;
            const outside = day < min || day > max;
            return (
              <span
                key={key}
                className={cn(
                  isShown && 'bg-primary/15',
                  isShown && (i % 7 === 0 || key === firstKey) && 'rounded-s-full',
                  isShown && (i % 7 === 6 || key === lastKey) && 'rounded-e-full',
                )}
              >
                <button
                  type="button"
                  disabled={outside}
                  onClick={() => {
                    setOpen(false);
                    onPick(day);
                  }}
                  className={cn(
                    'mx-auto grid size-7 place-items-center rounded-full disabled:opacity-30',
                    isToday
                      ? 'bg-primary font-semibold text-primary-foreground'
                      : cn(
                          'hover:bg-accent',
                          day.getMonth() === month.getMonth() ? 'text-foreground' : 'text-muted-foreground/50',
                        ),
                  )}
                  data-testid="calendar-month-day"
                  data-day={key}
                >
                  {day.getDate()}
                </button>
              </span>
            );
          })}
        </div>
      </PopoverContent>
    </Popover>
  );
}

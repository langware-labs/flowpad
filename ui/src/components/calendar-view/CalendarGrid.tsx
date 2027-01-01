/**
 * The Calendar by the hour: one day, or a week of them. Entries are blocks at their time, two at the same time side
 * by side; all-day ones, and the day's automations as ONE chip (its reminders as another), sit on the All day line. A click on an empty slot —
 * or a drag over several hours — starts a new event there; an event of the person's own can be dragged to another
 * time, and by its lower edge to another length.
 */
import { useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { cn } from '@src/lib/utils';
import {
  dayOf,
  formatter,
  isRun,
  runGroups,
  timeRange,
  waitsForAnswer,
  type AutomationRun,
  type CalendarEntry,
  type CalendarRow,
} from './calendar-entries';
import { MonthPopover } from './MonthPopover';
import { useNow } from './use-calendar';
import { CHIP_FAILED, NowChip, ROW_OFF, runIcon, RunsMenu, tally } from './run-rows';
import { useEndsIn, useRunCount } from './run-words';
import {
  addDays,
  DAY_MINUTES,
  dayKey,
  daysOf,
  minuteAt,
  minuteOf,
  momentOf,
  placeDay,
  STEP_MINUTES,
  stepDay,
  weekNumber,
  type GridView,
} from './week-grid';

/** One hour's height, and the hours column's width, in pixels. */
const HOUR = 46;
const GUTTER = 56;
/** Where the grid opens: the working day, not midnight. */
const OPENS_AT_HOUR = 7;
/** A press that travels less than this is a click, not a drag. */
const DRAG_PIXELS = 4;

interface Props {
  view: GridView;
  /** The shown day, or a day of the shown week. */
  day: Date;
  /** Today, at local midnight. */
  today: Date;
  rows: CalendarRow[];
  selectedId?: string | null;
  locale: string | undefined;
  weekStart: number;
  /** The first and the last day the calendar holds. */
  min: Date;
  max: Date;
  /** An event on the person's own Flowpad calendar: drawn in Flowpad's colour. */
  isOwn: (entry: CalendarEntry) => boolean;
  /** One the person may move: their own event, on their own calendar. */
  canMove: (entry: CalendarEntry) => boolean;
  /** The time a new event is being made at, while its dialog is open. */
  draft: { start: Date; end: Date } | null;
  onOpen: (row: CalendarRow) => void;
  onShow: (view: GridView, day: Date) => void;
  onNew: (start: Date, end: Date) => void;
  /** Resolves once the calendar holds the new time. */
  onMove: (entry: CalendarEntry, start: Date, end: Date) => Promise<void>;
}

/** What the pointer is doing: marking the time of a new event, or taking an event to another time or length. */
type Drag =
  | { kind: 'new'; col: number; to: number; /** Where it was pressed. */ y: number; moved: boolean }
  | {
      kind: 'move' | 'resize';
      entry: CalendarEntry;
      col: number;
      top: number;
      minutes: number;
      /** Where it was grabbed. */
      x: number;
      y: number;
      fromCol: number;
      fromTop: number;
      fromMinutes: number;
      moved: boolean;
      /** Dropped: waiting for the calendar to hold the new time. */
      saving?: boolean;
    };

const BLOCK = 'absolute overflow-hidden rounded-[6px] px-1.5 py-0.5 text-start text-[11px] leading-tight';

export function CalendarGrid({
  view,
  day,
  today,
  rows,
  selectedId,
  locale,
  weekStart,
  min,
  max,
  isOwn,
  canMove,
  draft,
  onOpen,
  onShow,
  onNew,
  onMove,
}: Props) {
  const { t } = useLingui();
  const days = useMemo(() => daysOf(view, day, weekStart), [view, day, weekStart]);
  const scroller = useRef<HTMLDivElement>(null);
  const columns = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const now = useNow();
  const endsIn = useEndsIn();

  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = OPENS_AT_HOUR * HOUR;
  }, []);

  // Each day's rows: timed entries as placed blocks, all-day entries and the day's automation runs for the line above.
  const perDay = useMemo(() => {
    const runs = rows.filter(isRun);
    const entries = rows.filter((r): r is CalendarEntry => !isRun(r));
    const timed = entries.filter((e) => !e.data.all_day);
    const wholeDay = entries.filter((e) => e.data.all_day);
    return days.map((d) => {
      const opens = d.getTime();
      const closes = addDays(d, 1).getTime();
      return {
        day: d,
        blocks: placeDay(timed, d),
        allDay: wholeDay.filter((e) => e.start.getTime() < closes && e.end.getTime() > opens),
        runs: runGroups(runs.filter((r) => dayOf(r.start).getTime() === opens)),
      };
    });
  }, [days, rows]);

  const time = formatter(locale, { timeStyle: 'short' });
  const title =
    view === 'day'
      ? formatter(locale, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }).format(days[0])
      : formatter(locale, { month: 'long', day: 'numeric', year: 'numeric' }).formatRange(days[0], days[6]);
  const week = weekNumber(days);
  const offset = -new Date().getTimezoneOffset();
  const zone = `GMT${offset < 0 ? '-' : '+'}${Math.floor(Math.abs(offset) / 60)}${offset % 60 ? `:${String(Math.abs(offset) % 60).padStart(2, '0')}` : ''}`;
  const before = stepDay(view, day, -1);
  const after = stepDay(view, day, 1);
  const stepName = view === 'day' ? t`day` : t`week`;

  const moving = drag && drag.kind !== 'new' ? drag : null;

  /** The column, and the minute of its day, under the pointer. */
  const at = (e: PointerEvent) => {
    const box = columns.current!.getBoundingClientRect();
    const width = (box.width - GUTTER) / days.length;
    const fromStart = document.dir === 'rtl' ? box.right - GUTTER - e.clientX : e.clientX - box.left - GUTTER;
    return {
      col: Math.min(days.length - 1, Math.max(0, Math.floor(fromStart / width))),
      y: e.clientY - box.top,
    };
  };

  const startNew = (e: PointerEvent, col: number) => {
    if (e.button !== 0 || drag) return;
    const { y } = at(e);
    columns.current!.setPointerCapture(e.pointerId);
    setDrag({ kind: 'new', col, to: minuteAt(y, HOUR), y, moved: false });
  };
  const startMove = (
    e: PointerEvent,
    kind: 'move' | 'resize',
    entry: CalendarEntry,
    col: number,
    top: number,
    minutes: number,
  ) => {
    e.stopPropagation();
    if (e.button !== 0 || drag) return;
    columns.current!.setPointerCapture(e.pointerId);
    setDrag({
      kind,
      entry,
      col,
      top,
      minutes,
      x: e.clientX,
      y: e.clientY,
      fromCol: col,
      fromTop: top,
      fromMinutes: minutes,
      moved: false,
    });
  };
  const onPointerMove = (e: PointerEvent) => {
    if (!drag || moving?.saving) return;
    const here = at(e);
    if (drag.kind === 'new') {
      const to = minuteAt(here.y, HOUR);
      const moved = drag.moved || Math.abs(here.y - drag.y) > DRAG_PIXELS;
      // Most pointer events land in the same quarter hour: nothing to draw again.
      if (to !== drag.to || moved !== drag.moved) setDrag({ ...drag, to, moved });
      return;
    }
    const moved =
      drag.moved || Math.abs(e.clientY - drag.y) > DRAG_PIXELS || Math.abs(e.clientX - drag.x) > DRAG_PIXELS;
    if (!moved) return;
    const delta = Math.round((((e.clientY - drag.y) / HOUR) * 60) / STEP_MINUTES) * STEP_MINUTES;
    if (drag.kind === 'resize') {
      const minutes = Math.min(DAY_MINUTES - drag.fromTop, Math.max(STEP_MINUTES, drag.fromMinutes + delta));
      if (minutes !== drag.minutes || !drag.moved) setDrag({ ...drag, minutes, moved });
    } else {
      const top = Math.min(DAY_MINUTES - drag.fromMinutes, Math.max(0, drag.fromTop + delta));
      if (top !== drag.top || here.col !== drag.col || !drag.moved) setDrag({ ...drag, top, col: here.col, moved });
    }
  };
  const onPointerUp = (e: PointerEvent) => {
    if (!drag || moving?.saving) return;
    columns.current?.releasePointerCapture(e.pointerId);
    if (drag.kind === 'new') {
      setDrag(null);
      const target = days[drag.col];
      const from = minuteAt(drag.y, HOUR);
      if (!drag.moved) {
        // A click: the half hour it landed in, for an hour.
        const start = Math.min(DAY_MINUTES - 60, Math.floor(((drag.y / HOUR) * 60) / 30) * 30);
        onNew(momentOf(target, start), momentOf(target, start + 60));
      } else if (from !== drag.to) {
        onNew(momentOf(target, Math.min(from, drag.to)), momentOf(target, Math.max(from, drag.to)));
      }
      return;
    }
    if (!drag.moved) {
      setDrag(null);
      onOpen(drag.entry);
      return;
    }
    if (drag.col === drag.fromCol && drag.top === drag.fromTop && drag.minutes === drag.fromMinutes) {
      setDrag(null);
      return;
    }
    // The block waits where it was dropped until the calendar holds the new time (or refuses it).
    const dropped: Drag = { ...drag, saving: true };
    setDrag(dropped);
    const target = days[drag.col];
    void onMove(drag.entry, momentOf(target, drag.top), momentOf(target, drag.top + drag.minutes)).finally(() =>
      setDrag((now) => (now === dropped ? null : now)),
    );
  };

  const place = (top: number, minutes: number, lane = 0, lanes = 1) => ({
    top: (top / 60) * HOUR + 1,
    height: Math.max((minutes / 60) * HOUR - 2, 18),
    insetInlineStart: `calc(${(lane / lanes) * 100}% + 2px)`,
    width: `calc(${100 / lanes}% - ${lane === lanes - 1 ? 10 : 4}px)`,
  });
  const look = (entry: CalendarEntry) =>
    waitsForAnswer(entry)
      ? 'border border-dashed border-amber-500 bg-amber-500/10'
      : isOwn(entry)
        ? 'border-s-[3px] border-primary bg-primary/30'
        : 'border-s-[3px] border-blue-500 bg-blue-500/20';
  const grid = { gridTemplateColumns: `${GUTTER}px repeat(${days.length}, minmax(0, 1fr))` };
  const navButton =
    'inline-flex h-7 items-center justify-center rounded-md border border-border text-xs font-medium text-foreground hover:bg-accent disabled:opacity-40';
  return (
    <div className="flex h-full flex-col" data-testid="calendar-grid" data-view={view}>
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border/40 px-3">
        <button
          type="button"
          className={cn(navButton, 'px-2.5')}
          onClick={() => onShow(view, today)}
          title={view === 'day' ? t`Today` : t`This week`}
          data-testid="calendar-grid-today"
        >
          {t`Today`}
        </button>
        <button
          type="button"
          className={cn(navButton, 'w-7')}
          onClick={() => onShow(view, before)}
          disabled={addDays(days[0], -1) < min}
          title={t`Previous ${stepName}`}
          aria-label={t`Previous ${stepName}`}
          data-testid="calendar-grid-previous"
        >
          <ChevronLeft className="size-4 rtl:rotate-180" />
        </button>
        <button
          type="button"
          className={cn(navButton, 'w-7')}
          onClick={() => onShow(view, after)}
          disabled={addDays(days.at(-1)!, 1) > max}
          title={t`Next ${stepName}`}
          aria-label={t`Next ${stepName}`}
          data-testid="calendar-grid-next"
        >
          <ChevronRight className="size-4 rtl:rotate-180" />
        </button>
        <MonthPopover
          shown={days}
          today={today}
          min={min}
          max={max}
          weekStart={weekStart}
          locale={locale}
          onPick={(picked) => onShow('day', picked)}
        >
          <button
            type="button"
            className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-sm font-medium text-foreground hover:bg-accent"
            title={t`Go to a date`}
            data-testid="calendar-grid-title"
          >
            {title}
            <ChevronDown className="size-3.5 text-muted-foreground" />
          </button>
        </MonthPopover>
        <span
          className="rounded bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground"
          title={t`Week of the year`}
        >
          {t`Week ${week}`}
        </span>
      </div>

      <div className="grid shrink-0 border-b border-border/40" style={grid}>
        <div className="self-end px-2 pb-1 text-end text-[10px] text-muted-foreground" title={t`Your time zone`}>
          {zone}
        </div>
        {days.map((d) => {
          const isToday = d.getTime() === today.getTime();
          const number = (
            <span
              className={cn(
                'grid size-7 place-items-center rounded-full text-sm',
                isToday ? 'bg-primary font-semibold text-primary-foreground' : 'font-medium text-foreground',
                view === 'week' && !isToday && 'hover:bg-accent',
              )}
            >
              {d.getDate()}
            </span>
          );
          return (
            <div key={d.getTime()} className="flex items-center gap-1.5 border-s border-border px-2 py-1.5">
              <span
                className={cn(
                  'text-[10px] font-semibold uppercase tracking-wide',
                  isToday ? 'text-primary' : 'text-muted-foreground',
                )}
              >
                {formatter(locale, { weekday: 'short' }).format(d)}
              </span>
              {view === 'week' ? (
                <button
                  type="button"
                  onClick={() => onShow('day', d)}
                  title={t`See this day`}
                  data-testid="calendar-grid-daynum"
                  data-day={dayKey(d)}
                >
                  {number}
                </button>
              ) : (
                number
              )}
            </div>
          );
        })}
      </div>

      <div className="grid shrink-0 border-b border-border/40" style={grid} data-testid="calendar-grid-allday">
        <div className="px-2 py-1.5 text-end text-[10px] text-muted-foreground">{t`All day`}</div>
        {perDay.map(({ day: d, allDay, runs }) => (
          <div key={d.getTime()} className="flex min-w-0 flex-col gap-0.5 border-s border-border p-1">
            {runs.map((group) => (
              <RunsChip key={group[0].id} runs={group} locale={locale} selectedId={selectedId} onOpen={onOpen} />
            ))}
            {allDay.map((entry) => (
              <button
                key={entry.id}
                type="button"
                onClick={() => onOpen(entry)}
                className={cn(
                  'h-5 w-full truncate rounded px-1.5 text-start text-[11px] text-foreground',
                  look(entry),
                  entry.id === selectedId && 'ring-2 ring-primary',
                )}
                title={entry.data.title ?? ''}
                data-testid="calendar-grid-event"
                data-entry={entry.id}
              >
                {entry.data.title || t`Untitled event`}
              </button>
            ))}
          </div>
        ))}
      </div>

      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto" data-testid="calendar-grid-hours">
        <div
          ref={columns}
          className="relative grid touch-none select-none"
          style={{ ...grid, height: 24 * HOUR }}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={() => setDrag(null)}
        >
          <div className="relative">
            {Array.from({ length: 23 }, (_, i) => i + 1).map((hour) => (
              <div
                key={hour}
                className="absolute end-2 text-[10px] text-muted-foreground"
                style={{ top: hour * HOUR - 6 }}
              >
                {formatter(locale, { hour: 'numeric' }).format(new Date(2000, 0, 1, hour))}
              </div>
            ))}
          </div>
          {perDay.map(({ day: d, blocks }, col) => {
            const isToday = d.getTime() === today.getTime();
            const pressed = drag?.kind === 'new' ? minuteAt(drag.y, HOUR) : 0;
            const drafted =
              drag?.kind === 'new' && drag.col === col && drag.moved
                ? { top: Math.min(pressed, drag.to), minutes: Math.abs(drag.to - pressed) }
                : draft && dayOf(draft.start).getTime() === d.getTime()
                  ? {
                      top: minuteOf(draft.start),
                      minutes: Math.max(STEP_MINUTES, (draft.end.getTime() - draft.start.getTime()) / 60_000),
                    }
                  : null;
            return (
              <div
                key={d.getTime()}
                className="relative cursor-pointer border-s border-border"
                style={{
                  backgroundImage: 'linear-gradient(hsl(var(--border)) 1px, transparent 1px)',
                  backgroundSize: `100% ${HOUR}px`,
                }}
                onPointerDown={(e) => startNew(e, col)}
                title={t`Click, or drag, to add an event`}
                data-testid="calendar-grid-day"
                data-day={dayKey(d)}
              >
                {blocks.map(({ row: entry, top, minutes, lane, lanes }) => {
                  const movable = canMove(entry);
                  const lifted = moving?.entry.id === entry.id && moving.moved;
                  const cancelled = entry.data.status === 'cancelled';
                  const ends = endsIn(entry, now);
                  return (
                    <button
                      key={entry.id}
                      type="button"
                      // A movable block answers the pointer itself (a press may become a drag); the keyboard still clicks.
                      onPointerDown={(e) =>
                        movable ? startMove(e, 'move', entry, col, top, minutes) : e.stopPropagation()
                      }
                      onClick={(e) => (!movable || e.detail === 0) && onOpen(entry)}
                      className={cn(
                        BLOCK,
                        look(entry),
                        // Going on now: red edge, frame and tint over the entry's own look.
                        ends && 'border-red-600 bg-red-600/20 shadow-[inset_0_0_0_1.5px_theme(colors.red.600)]',
                        movable && 'cursor-grab',
                        lifted && 'opacity-30',
                        cancelled && 'opacity-60',
                        entry.id === selectedId && 'ring-2 ring-primary',
                      )}
                      style={place(top, minutes, lane, lanes)}
                      title={`${entry.data.title ?? ''}\n${timeRange(entry, locale)}`}
                      data-testid="calendar-grid-event"
                      data-entry={entry.id}
                      data-movable={movable || undefined}
                      data-now={ends ? true : undefined}
                    >
                      <span
                        className={cn(
                          'block truncate font-medium text-foreground',
                          cancelled && 'line-through',
                          ends && 'pe-10',
                        )}
                      >
                        {entry.data.title || t`Untitled event`}
                      </span>
                      {ends && <NowChip className="absolute end-1 top-1" />}
                      {minutes >= 45 &&
                        (ends ? (
                          <span className="block truncate text-foreground">
                            {ends} · {time.format(entry.end)}
                          </span>
                        ) : (
                          <span className="block truncate text-muted-foreground">
                            {timeRange(entry, locale)}
                            {waitsForAnswer(entry) && ` · ${t`Not answered`}`}
                          </span>
                        ))}
                      {movable && (
                        <span
                          className="absolute inset-x-0 bottom-0 h-1.5 cursor-ns-resize"
                          onPointerDown={(e) => startMove(e, 'resize', entry, col, top, minutes)}
                          data-testid="calendar-grid-resize"
                        />
                      )}
                    </button>
                  );
                })}
                {moving?.moved && moving.col === col && (
                  <div
                    className={cn(
                      BLOCK,
                      look(moving.entry),
                      'pointer-events-none z-10 shadow-lg ring-2 ring-primary',
                      moving.saving && 'opacity-70',
                    )}
                    style={place(moving.top, moving.minutes)}
                    data-testid="calendar-grid-moving"
                  >
                    <span className="block truncate font-medium text-foreground">{moving.entry.data.title}</span>
                    <span className="block truncate text-muted-foreground">
                      {time.formatRange(momentOf(d, moving.top), momentOf(d, moving.top + moving.minutes))}
                    </span>
                  </div>
                )}
                {drafted && drafted.minutes > 0 && (
                  <div
                    className={cn(BLOCK, 'pointer-events-none border border-dashed border-primary bg-primary/10')}
                    style={place(drafted.top, drafted.minutes)}
                    data-testid="calendar-grid-draft"
                  >
                    <span className="block truncate text-muted-foreground">
                      {time.formatRange(momentOf(d, drafted.top), momentOf(d, drafted.top + drafted.minutes))}
                    </span>
                  </div>
                )}
                {isToday && (
                  <div
                    className="pointer-events-none absolute inset-x-0 z-10 h-0.5 bg-red-500"
                    style={{ top: (minuteOf(now) / 60) * HOUR }}
                    data-testid="calendar-grid-now"
                  >
                    <span className="absolute -start-1 -top-[3px] size-2 rounded-full bg-red-500" />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** A day's automations, or its reminders: one chip, whatever their number. The ones that are off are counted apart, in
 *  words of their own (`tail`) that a narrow column never cuts; a day of only those is dimmed. */
function RunsChip({ runs, locale, selectedId, onOpen }: { runs: AutomationRun[] } & Pick<Props, 'locale' | 'selectedId' | 'onOpen'>) {
  const { t } = useLingui();
  const countOf = useRunCount();
  const { count, failed, off } = tally(runs);
  const only = runs.length === 1 ? runs[0] : null;
  const Icon = runIcon(runs[0]);
  const counted = countOf(runs, count);
  const said = failed ? t`${counted} · ${failed} failed` : counted;
  const label = only ? only.run.name || t`Untitled automation` : count ? said : t`${off} off`;
  const tail = !off ? '' : only ? t`Off` : count ? t`· ${off} off` : '';
  const chip = (
    <button
      type="button"
      className={cn(
        'flex h-5 w-full items-center gap-1 rounded border px-1.5 text-start text-[11px] text-foreground',
        failed ? CHIP_FAILED : 'border-border bg-muted/20',
        !count && ROW_OFF,
      )}
      onClick={only ? () => onOpen(only) : undefined}
      title={tail ? `${label} ${tail}` : label}
      data-testid={only ? 'calendar-grid-run' : 'calendar-grid-runs'}
    >
      <Icon className="size-3 shrink-0 text-muted-foreground" aria-hidden />
      <span className="truncate">{label}</span>
      {tail && <span className="shrink-0 text-muted-foreground">{tail}</span>}
    </button>
  );
  if (only) return chip;
  return (
    <RunsMenu
      runs={runs}
      locale={locale}
      selectedId={runs.some((r) => r.id === selectedId) ? selectedId : null}
      onOpen={onOpen}
    >
      {chip}
    </RunsMenu>
  );
}

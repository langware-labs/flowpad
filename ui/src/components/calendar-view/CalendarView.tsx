/**
 * Calendar — the person's own Flowpad events, the entries of the calendars they connected, and the runs of their
 * automations: by the hour (a week, or a day) or as a list by day (upcoming, or past):
 * `/dock/calendar[/<row id>][?view=day|upcoming|past][&date=YYYY-MM-DD][&show=<mark>,<mark>]`. No `view` is the week.
 *
 * It follows the Stream Inbox: Flowpad's own is always there, other calendars overlay it, and the marks in the bar
 * narrow the list to what they stand for. A calendar that needs the person is counted in the warnings chip; it never
 * takes the page. Which providers there are is whatever is installed: every driver of the `calendar` family can be
 * added here, and the page names none. Adding one, its setup and its on/off are the data sources' own
 * (`DataSourceDialog`, `openSourceSetup`, `ChannelList`).
 */
import { useCallback, useMemo, useState, type MouseEvent } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowLeft, Calendar, CalendarDays, CalendarRange, History, Plus, RefreshCw, Search, SlidersHorizontal } from 'lucide-react';
import flowpadIcon from '@src/assets/flowpad-icon.png';
import type { DataDriver, DataSource } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { lucideByName } from '@src/lib/lucide-by-name';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { SourcesMark } from '@src/components/errors/SourcesMark';
import { attentionHeadline, attentionReason, markOf, needsPerson } from '@src/components/data-sources/source-attention';
import { useSourceGlyphs } from '@src/components/data-sources/SourceGlyph';
import { pullNow } from '@src/components/data-sources/source-pull';
import {
  calendarChoices,
  isCalendarDriverSpec,
  type SourceChoice,
} from '@src/components/data-sources/use-source-specs';
import { useSourceDelete } from '@src/components/data-sources/use-source-delete';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import {
  BuiltInGlyph,
  BuiltInMark,
  ChannelList,
} from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { AUTOMATIONS_CHANNEL, FLOWPAD_CHANNEL } from '@src/components/stream-inbox-view/channel-owner';
import { MARK, MARK_GREYED, MARK_SELECTED, ROW_CONTROL } from '@src/components/stream-inbox-view/marks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { ViewType } from '@src/types/ViewType';
import { AutomationRunPanel } from './AutomationRunPanel';
import { isPast, isReminder, isRun, type CalendarEntry, type CalendarRow } from './calendar-entries';
import { CalendarEntryList } from './CalendarEntryList';
import { useIsMobile } from '@src/hooks/use-mobile';
import { MobileAgenda } from './MobileAgenda';
import { CalendarGrid } from './CalendarGrid';
import { CalendarEntryPanel } from './CalendarEntryPanel';
import { sendNewTime } from './event-invite';
import { NewEventDialog } from './NewEventDialog';
import { dueFirst } from '@src/components/needs-you/use-marks';
import { useNeedsYou } from '@src/components/needs-you/use-needs-you';
import { PendingEventsMenu } from './PendingEventsMenu';
import { ReminderPanel } from './ReminderPanel';
import {
  FUTURE_DAYS,
  PAST_DAYS,
  useAutomationRuns,
  useCalendarEntries,
  useCalendarSources,
  useToday,
} from './use-calendar';
import { addDays, dayKey, firstWeekday, isGridView, parseDay } from './week-grid';

const NO_MARKS: ReadonlySet<string> = new Set();
const VIEWS = ['day', 'week', 'upcoming', 'past'] as const;
type View = (typeof VIEWS)[number];

export function CalendarView() {
  const { t, i18n } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const mobile = useIsMobile();
  const [showSources, setShowSources] = useState(false);
  const locale = i18n.locale || undefined;
  const weekStart = useMemo(() => firstWeekday(locale), [locale]);
  // The view and its day ride the address; an address that names no view is the week, no day is today.
  const asked = currentDock?.options?.view as View | undefined;
  const view: View = asked && VIEWS.includes(asked) ? asked : 'week';
  const past = view === 'past';
  const openId = currentDock?.pointer || null;
  const now = useToday();
  const dateKey = currentDock?.options?.date;
  const day = useMemo(() => parseDay(dateKey, now), [dateKey, now]);
  const { specs, specFor, sources, loading: sourcesLoading } = useCalendarSources();
  const { entries, loading: entriesLoading, reading, refetch: refetchEntries } = useCalendarEntries(sources);
  const { events, pendingEvents } = useNeedsYou();
  // The picked marks ride the address. The runs are not asked for while the marks leave the automations and Flowpad's
  // own, the reminders', out — unless the address names a row, which may be a run.
  const marks = currentDock?.options?.show;
  const { runs, refetch: refetchRuns } = useAutomationRuns(now, {
    enabled: !marks || !!openId || marks.split(',').some((m) => m === AUTOMATIONS_CHANNEL || m === FLOWPAD_CHANNEL),
  });
  const sourceOf = (entry: CalendarEntry) => sources.find((s) => s.id === entry.sourceId);
  // The add dialog, and the calendar it opens on when one was pressed.
  const [adding, setAdding] = useState<{ initial?: SourceChoice } | null>(null);
  // The New event dialog, and the time it opens on when a slot of the grid was pressed.
  const [creating, setCreating] = useState<{ start?: Date; end?: Date } | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const { deleting, setDeleting, remove, confirm } = useSourceDelete();

  // Flowpad's own calendar is one mark, whatever its row is called; a calendar a person must act on is counted in
  // the warnings chip; the rest are a mark each.
  const { own, flagged, marked } = useMemo(() => {
    const own = sources.filter((s) => specFor(s.provider)?.own_events);
    const flagged = sources.filter((s) => !own.includes(s) && needsPerson(s));
    return { own, flagged, marked: sources.filter((s) => !own.includes(s) && !flagged.includes(s)) };
  }, [sources, specFor]);
  const isOwnSource = useCallback((sourceId: string) => own.some((s) => s.id === sourceId), [own]);
  const markOfSource = useCallback(
    (sourceId: string) => (isOwnSource(sourceId) ? FLOWPAD_CHANNEL : sourceId),
    [isOwnSource],
  );

  // The picked marks ride the address. Every mark is lit by default; a click shows only that one, or all again when
  // it is already the only one; ⌘/Ctrl-click adds or removes it.
  const selected = useMemo(() => (marks ? new Set(marks.split(',').filter(Boolean)) : NO_MARKS), [marks]);
  const filtering = selected.size > 0;
  const lit = (key: string) => !filtering || selected.has(key);

  const loading = sourcesLoading || entriesLoading;
  const go = useCallback(
    (
      entryId: string | null,
      to: View = view,
      marks: ReadonlySet<string> = selected,
      date: string | null | undefined = dateKey,
    ) =>
      navigation.openDock(
        DockPointer.forCalendar(entryId, {
          view: to,
          date: isGridView(to) ? date : null,
          show: [...marks],
        }),
      ),
    [navigation, view, selected, dateKey],
  );
  const allKeys = [FLOWPAD_CHANNEL, ...marked.map((s) => s.id), AUTOMATIONS_CHANNEL];
  const pick = (key: string, e: MouseEvent) => {
    let next: Set<string>;
    if (filtering && (e.metaKey || e.ctrlKey)) {
      next = new Set(selected);
      if (next.has(key)) next.delete(key);
      else next.add(key);
    } else {
      next = selected.size === 1 && selected.has(key) ? new Set() : new Set([key]);
    }
    go(null, view, allKeys.every((k) => next.has(k)) ? NO_MARKS : next);
  };
  const markHint = t`Click: show only this · ⌘/Ctrl-click: add or remove`;

  const rows = useMemo<CalendarRow[]>(() => {
    if (!filtering) return [...entries, ...runs];
    return [
      ...entries.filter((e) => selected.has(markOfSource(e.sourceId))),
      ...runs.filter((r) => selected.has(isReminder(r) ? FLOWPAD_CHANNEL : AUTOMATIONS_CHANNEL)),
    ];
  }, [entries, runs, filtering, selected, markOfSource]);

  // As the rail lists them, but opened in the view on screen: on its own day, or today when it began before. Past
  // never lists them.
  const pending = useMemo(
    () =>
      dueFirst(
        pendingEvents.flatMap(({ id, start }) => {
          const item = events.find(({ key }) => key === id);
          const open = () => go(id, past ? 'upcoming' : view, selected, dayKey(start < now ? now : start));
          return item ? [{ ...item, open }] : [];
        }),
      ),
    [pendingEvents, events, go, past, view, selected, now],
  );
  const openEntry = useCallback((entry: CalendarRow) => go(entry.id), [go]);
  // What the address names is looked up among everything, not only what the marks leave listed.
  const open = openId ? (entries.find((e) => e.id === openId) ?? runs.find((r) => r.id === openId)) : undefined;
  const openRun = open && isRun(open) ? open : null;
  const openEvent = open && !isRun(open) ? open : null;
  const openSourceRow = openEvent ? sourceOf(openEvent) : undefined;

  const refresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all(
        sources
          .filter((s) => s.isActive)
          .map(async (source) => {
            const { ok, text } = await pullNow(source);
            if (!ok) notify.error({ title: source.name || source.provider, message: text });
          }),
      );
      await refetchRuns();
    } finally {
      setRefreshing(false);
    }
  };

  const pill = (to: View, label: string, Icon: typeof History) => (
    <button
      type="button"
      role="tab"
      aria-selected={view === to}
      // What is open beside the view stays open: only the view changes.
      onClick={() => view !== to && go(openId, to)}
      className={cn(
        'flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium transition-colors',
        view === to ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
      )}
      data-testid={isGridView(to) ? `calendar-tab-${to}` : `calendar-${to}`}
    >
      <Icon className="size-3.5" />
      {label}
    </button>
  );

  // Dropped on another time: the calendar is told, and the block follows what it then holds. Its guests are told
  // after — the block does not wait for them.
  const move = async (entry: CalendarEntry, start: Date, end: Date) => {
    const source = sourceOf(entry);
    if (!source) return;
    try {
      await source.updateItem(entry.id, { start: start.toISOString(), end: end.toISOString() });
      await refetchEntries();
    } catch (err) {
      notify.error({ title: t`The event was not moved`, message: errorMessage(err, '') });
      return;
    }
    sendNewTime(entry, start, end, t`New time: ${entry.data.title ?? ''}`).catch((err) =>
      notify.error({ title: t`The guests were not told of the new time`, message: errorMessage(err, '') }),
    );
  };

  const listed = rows.some((e) => isPast(e, now) === past);
  const grid = isGridView(view);
  const body = loading ? (
    mobile && <p className="mobile-subtitle p-4"><Trans>Reading your calendar…</Trans></p>
  ) : mobile ? (
    !openId && <MobileAgenda
      key={view + dayKey(day)}
      view={view}
      rows={rows}
      day={day}
      today={now}
      weekStart={weekStart}
      onShow={(to, date) => go(null, to, selected, dayKey(date))}
      onOpen={openEntry}
    />
  ) : isGridView(view) ? (
    <CalendarGrid
      view={view}
      day={day}
      today={now}
      rows={rows}
      selectedId={openId}
      locale={locale}
      weekStart={weekStart}
      min={addDays(now, -PAST_DAYS)}
      max={addDays(now, FUTURE_DAYS)}
      isOwn={(entry) => isOwnSource(entry.sourceId)}
      canMove={(entry) =>
        isOwnSource(entry.sourceId) && !!entry.data.organizer?.me && entry.data.status !== 'cancelled'
      }
      draft={creating?.start && creating.end ? { start: creating.start, end: creating.end } : null}
      onOpen={openEntry}
      onShow={(to, date) => go(null, to, selected, dayKey(date))}
      onNew={(start, end) => own[0] && setCreating({ start, end })}
      onMove={move}
    />
  ) : listed ? (
    <CalendarEntryList
      entries={rows}
      now={now}
      past={past}
      specOf={(entry) => specFor(sourceOf(entry)?.provider ?? '')}
      selectedId={openId}
      onOpen={openEntry}
    />
  ) : (
    <div
      className="flex min-h-48 flex-col items-center justify-center gap-3 px-4 py-6 text-center text-sm text-muted-foreground"
      data-testid="calendar-empty"
    >
      {reading || marked.some((s) => s.isActive && !s.last_synced_at) ? (
        <Trans>Reading your calendar…</Trans>
      ) : past ? (
        <Trans>No past entries</Trans>
      ) : (
        <Trans>Nothing coming up</Trans>
      )}
      {/* Nobody connected a calendar yet: the ones Flowpad offers, a press away. */}
      {marked.length + flagged.length === 0 && !filtering && (
        <div className="flex flex-wrap justify-center gap-2">
          {calendarChoices(specs).map((choice) => (
            <CalendarButton
              key={choice.key}
              iconName={choice.iconName}
              label={t`Connect ${choice.label}`}
              onClick={() => setAdding({ initial: choice })}
              testId="connect-calendar"
            />
          ))}
        </div>
      )}
    </div>
  );

  const flaggedCount = flagged.length;
  const seeAll = (
    <button
      type="button"
      className="w-full border-t border-border/60 px-3 py-2 text-start text-xs text-primary hover:bg-accent"
      onClick={() => navigation.openTab(ViewType.DATA_SOURCES)}
    >
      {t`See all sources`}
    </button>
  );

  return (
    <div className={mobile ? 'mobile-page' : 'flex h-full flex-col'} data-testid="calendar-view">
      {mobile && (
        <header className="mobile-header">
          {openId ? (
            <>
              <button className="mobile-action" aria-label={t`Back to calendar`} onClick={() => go(null)}>
                <ArrowLeft className="size-5 rtl:-scale-x-100" />
              </button>
              <h1 className="mobile-title flex-1">
                {currentDock?.options?.created === '1' ? t`Event created` : openRun ? (isReminder(openRun) ? t`Reminder` : t`Automation`) : t`Event`}
              </h1>
            </>
          ) : (
            <>
              <h1 className="mobile-title min-w-0 flex-1 truncate">{past ? t`Past` : t`Calendar`}</h1>
              <button className="mobile-action" aria-label={t`Search`} onClick={() => navigation.openSearch()}>
                <Search className="size-5" />
              </button>
              <button
                className="mobile-action relative"
                aria-label={t`Calendars`}
                aria-expanded={showSources}
                onClick={() => setShowSources(!showSources)}
              >
                <SlidersHorizontal className="size-5" />
                {(flaggedCount > 0 || filtering) && <span className="absolute end-1 top-1 size-2 rounded-full bg-amber-500" />}
              </button>
              <button
                className="mobile-action rounded-full bg-primary text-primary-foreground disabled:opacity-40"
                aria-label={t`New event`}
                data-testid="calendar-new-event"
                disabled={!own[0]}
                onClick={() => setCreating(grid && +day !== +now
                  ? { start: new Date(day.getFullYear(), day.getMonth(), day.getDate(), 9) }
                  : {})}
              >
                <Plus className="size-5" />
              </button>
            </>
          )}
        </header>
      )}
      <div className={cn('flex shrink-0 items-center gap-2 border-b px-3 py-1.5 max-md:flex-wrap', mobile && (!showSources || openId) && 'hidden')}>
        {mobile ? (
          <Button variant="ghost" className="h-11" onClick={() => go(null, 'past')}>
            <History /><Trans>Past</Trans>
          </Button>
        ) : (
          <>
            <Button
              className="h-8 px-3 text-xs"
              onClick={() => setCreating({})}
              disabled={own.length === 0}
              title={t`New event`}
              data-testid="calendar-new-event"
            >
              <Plus />
              <Trans>New event</Trans>
            </Button>
            <div
              className="flex items-center gap-0.5 rounded-md bg-muted/40 p-0.5"
              role="tablist"
              aria-label={t`Calendar view`}
            >
              {pill('day', t`Day`, Calendar)}
              {pill('week', t`Week`, CalendarRange)}
              {pill('upcoming', t`Upcoming`, CalendarDays)}
              {pill('past', t`Past`, History)}
            </div>
            <PendingEventsMenu items={pending} selectedId={openId} />
          </>
        )}
        <div
          className={cn('ms-auto flex min-w-0 items-center gap-2', mobile && 'flex-wrap [&_button]:min-h-11 [&_button]:min-w-11')}
          role="toolbar"
          aria-label={t`Calendars`}
          data-testid="calendar-sources"
        >
          {flaggedCount > 0 && (
            <SourcesMark sources={flagged} footer={seeAll} />
          )}
          <BuiltInMark
            channel={FLOWPAD_CHANNEL}
            label={t`Flowpad — your own events and reminders`}
            glyph={<img src={flowpadIcon} alt="" className="size-[17px] rounded-sm" />}
            pressed={lit(FLOWPAD_CHANNEL)}
            selected={filtering && selected.has(FLOWPAD_CHANNEL)}
            onClick={(e) => pick(FLOWPAD_CHANNEL, e)}
            hint={markHint}
          />
          {marked.map((source) => (
            <CalendarMark
              key={source.id}
              source={source}
              spec={specFor(source.provider)}
              pressed={lit(source.id)}
              selected={filtering && selected.has(source.id)}
              onClick={(e) => pick(source.id, e)}
              hint={markHint}
            />
          ))}
          <BuiltInMark
            channel={AUTOMATIONS_CHANNEL}
            label={t`Automations — when your automations run`}
            glyph={<BuiltInGlyph icon="Zap" />}
            pressed={lit(AUTOMATIONS_CHANNEL)}
            selected={filtering && selected.has(AUTOMATIONS_CHANNEL)}
            onClick={(e) => pick(AUTOMATIONS_CHANNEL, e)}
            hint={markHint}
          />
          <Button
            variant="ghost"
            size="icon"
            className={ROW_CONTROL}
            onClick={() => setAdding({})}
            aria-label={t`Add a calendar`}
            title={t`Add a calendar`}
            data-testid="calendar-add"
          >
            <Plus />
          </Button>
          {marked.length + flagged.length > 0 && (
            <Popover>
              <PopoverTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className={ROW_CONTROL}
                  aria-label={t`Calendar details`}
                  title={t`Calendar details`}
                  data-testid="calendar-details"
                >
                  <SlidersHorizontal />
                </Button>
              </PopoverTrigger>
              {/* `onFocusOutside` is refused: a switch disables itself while it saves, and the lost focus
                  would close the list mid-action. */}
              <PopoverContent align="end" className="w-72 p-0" onFocusOutside={(e) => e.preventDefault()}>
                <ChannelList
                  title={t`Calendars`}
                  sources={[...marked, ...flagged]}
                  specFor={specFor}
                  onDelete={setDeleting}
                  footer={seeAll}
                />
              </PopoverContent>
            </Popover>
          )}
          <Button
            variant="ghost"
            size="icon"
            className="size-7"
            onClick={() => void refresh()}
            disabled={refreshing || loading}
            aria-label={t`Refresh`}
            title={t`Refresh`}
            data-testid="calendar-refresh"
          >
            <RefreshCw className={cn('size-3.5', (refreshing || reading) && 'animate-spin')} />
          </Button>
        </div>
      </div>
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div
          className={cn('min-w-0 flex-1', mobile ? 'flex flex-col' : !grid && 'overflow-y-auto', openId && !(mobile && loading) && 'max-md:hidden')}
          data-testid="calendar-list"
        >
          {body}
        </div>
        {openId && !loading && (
          <div className="w-full shrink-0 overflow-y-auto border-border p-3 md:w-[420px] md:border-s">
            {openRun && isReminder(openRun) ? (
              <ReminderPanel key={openId} row={openRun} onClose={() => go(null)} />
            ) : openRun ? (
              <AutomationRunPanel key={openId} row={openRun} onClose={() => go(null)} />
            ) : (
              <CalendarEntryPanel
                key={openId}
                mobile={mobile}
                entry={openEvent}
                source={openSourceRow}
                spec={openSourceRow && specFor(openSourceRow.provider)}
                onClose={() => go(null)}
              />
            )}
          </div>
        )}
      </div>
      {creating && own[0] && (
        <NewEventDialog
          calendar={own[0]}
          start={creating.start}
          end={creating.end}
          onClose={() => setCreating(null)}
          onCreated={(entryId, date) => {
            setCreating(null);
            if (mobile) {
              void refetchEntries();
              navigation.openDock(DockPointer.forCalendar(entryId, { view: 'day', date }).withOption('created', '1'));
              return;
            }
            // The new event is open beside the view it was made in; made from the list, it is on Upcoming.
            go(entryId, grid ? view : 'upcoming', NO_MARKS);
          }}
        />
      )}
      {adding && (
        <DataSourceDialog
          open
          onOpenChange={(next) => !next && setAdding(null)}
          only={isCalendarDriverSpec}
          initial={adding.initial}
          variant="calendar"
        />
      )}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(next) => !next && setDeleting(null)}
        variant="destructive"
        {...confirm}
        onConfirm={() => deleting && void remove(deleting)}
      />
    </div>
  );
}

function CalendarButton({
  iconName,
  label,
  onClick,
  testId,
}: {
  iconName: string;
  label: string;
  onClick: () => void;
  testId: string;
}) {
  const Glyph = lucideByName(iconName);
  return (
    <Button variant="outline" size="sm" onClick={onClick} data-testid={testId}>
      <Glyph className="me-1.5 size-3.5" />
      {label}
    </Button>
  );
}

/** One calendar in the toolbar: press it to list only its entries; its page and its switch are in the details. */
function CalendarMark({
  source,
  spec,
  pressed,
  selected,
  onClick,
  hint,
}: {
  source: DataSource;
  spec: DataDriver | undefined;
  pressed: boolean;
  selected: boolean;
  onClick: (e: MouseEvent) => void;
  hint: string;
}) {
  const { t } = useLingui();
  const { Base, Badge } = useSourceGlyphs()(spec, '', source.id);
  const reason = attentionReason(source);
  const state = markOf(reason);
  const name = source.name || source.provider;
  const said =
    state === 'off'
      ? t`paused`
      : !reason
        ? source.account_key
        : reason.kind === 'setup'
          ? t`Setup required`
          : attentionHeadline(reason); // parked, or retrying by itself: either way, why
  const label = said ? `${name} · ${said}` : name;
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={pressed}
      aria-description={hint}
      className={cn(
        MARK,
        'bg-background',
        state === 'parked' ? 'border-amber-500/40' : 'border-border',
        state === 'off' && 'border-dashed',
        (state === 'off' || !pressed) && MARK_GREYED,
        selected && MARK_SELECTED,
      )}
      aria-label={label}
      title={`${label}\n${hint}`}
      data-testid="calendar-mark"
      data-state={state}
    >
      <IconWithBadge Base={Base} Badge={Badge} className="size-[17px]" />
    </button>
  );
}

/**
 * Calendar — one list by day of the person's own Flowpad events, the entries of the calendars they connected, and
 * the runs of their automations: `/dock/calendar[/<row id>][?view=past][&show=<mark>,<mark>]`.
 *
 * It follows the Stream Inbox: Flowpad's own is always there, other calendars overlay it, and the marks in the bar
 * narrow the list to what they stand for. A calendar that needs the person is counted in the warnings chip; it never
 * takes the page. Which providers there are is whatever is installed: every driver of the `calendar` family can be
 * added here, and the page names none. Adding one, its setup and its on/off are the data sources' own
 * (`DataSourceDialog`, `openSourceSetup`, `ChannelList`).
 */
import { useCallback, useMemo, useState, type MouseEvent } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CalendarDays, History, Plus, RefreshCw, SlidersHorizontal } from 'lucide-react';
import flowpadIcon from '@src/assets/flowpad-icon.png';
import type { DataDriver, DataSource } from '@sdk';
import { cn } from '@src/lib/utils';
import { lucideByName } from '@src/lib/lucide-by-name';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { attentionHeadline, attentionReason, markOf, needsPerson } from '@src/components/data-sources/source-attention';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { pullNow } from '@src/components/data-sources/source-parts';
import {
  calendarChoices,
  isCalendarDriverSpec,
  type SourceChoice,
} from '@src/components/data-sources/use-source-specs';
import { useSourceDelete } from '@src/components/data-sources/use-source-delete';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import {
  AutomationsGlyph,
  BuiltInMark,
  ChannelList,
  ChannelWarningsChip,
} from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { AUTOMATIONS_CHANNEL, FLOWPAD_CHANNEL } from '@src/components/stream-inbox-view/channel-owner';
import { MARK, MARK_GREYED, MARK_SELECTED, ROW_CONTROL } from '@src/components/stream-inbox-view/marks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { ViewType } from '@src/types/ViewType';
import { AutomationRunPanel } from './AutomationRunPanel';
import { isPast, isRun, type CalendarEntry, type CalendarRow } from './calendar-entries';
import { CalendarEntryList } from './CalendarEntryList';
import { CalendarEntryPanel } from './CalendarEntryPanel';
import { NewEventDialog } from './NewEventDialog';
import { useAutomationRuns, useCalendarEntries, useCalendarSources, useToday } from './use-calendar';

const NO_MARKS: ReadonlySet<string> = new Set();

export function CalendarView() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const past = currentDock?.options?.view === 'past';
  const openId = currentDock?.pointer || null;
  const now = useToday();
  const { specs, specFor, sources, loading: sourcesLoading } = useCalendarSources();
  const { entries, loading: entriesLoading, reading } = useCalendarEntries(sources);
  // The picked marks ride the address. The runs are not asked for while the marks leave the automations out —
  // unless the address names a row, which may be a run.
  const marks = currentDock?.options?.show;
  const { runs, refetch: refetchRuns } = useAutomationRuns(now, {
    enabled: !marks || !!openId || marks.split(',').includes(AUTOMATIONS_CHANNEL),
  });
  const sourceOf = (entry: CalendarEntry) => sources.find((s) => s.id === entry.sourceId);
  // The add dialog, and the calendar it opens on when one was pressed.
  const [adding, setAdding] = useState<{ initial?: SourceChoice } | null>(null);
  const [creating, setCreating] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const { deleting, setDeleting, remove, confirm } = useSourceDelete();

  // Flowpad's own calendar is one mark, whatever its row is called; a calendar a person must act on is counted in
  // the warnings chip; the rest are a mark each.
  const { own, flagged, marked } = useMemo(() => {
    const own = sources.filter((s) => specFor(s.provider)?.own_events);
    const flagged = sources.filter((s) => !own.includes(s) && needsPerson(s));
    return { own, flagged, marked: sources.filter((s) => !own.includes(s) && !flagged.includes(s)) };
  }, [sources, specFor]);
  const markOfSource = useCallback(
    (sourceId: string) => (own.some((s) => s.id === sourceId) ? FLOWPAD_CHANNEL : sourceId),
    [own],
  );

  // The picked marks ride the address. Every mark is lit by default; a click shows only that one, or all again when
  // it is already the only one; ⌘/Ctrl-click adds or removes it.
  const selected = useMemo(() => (marks ? new Set(marks.split(',').filter(Boolean)) : NO_MARKS), [marks]);
  const filtering = selected.size > 0;
  const lit = (key: string) => !filtering || selected.has(key);

  const loading = sourcesLoading || entriesLoading;
  const go = useCallback(
    (entryId: string | null, showPast = past, marks: ReadonlySet<string> = selected) =>
      navigation.openDock(DockPointer.forCalendar(entryId, { past: showPast, show: [...marks] })),
    [navigation, past, selected],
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
    go(null, past, allKeys.every((k) => next.has(k)) ? NO_MARKS : next);
  };
  const markHint = t`Click: show only this · ⌘/Ctrl-click: add or remove`;

  const rows = useMemo<CalendarRow[]>(() => {
    if (!filtering) return [...entries, ...runs];
    return [
      ...entries.filter((e) => selected.has(markOfSource(e.sourceId))),
      ...(selected.has(AUTOMATIONS_CHANNEL) ? runs : []),
    ];
  }, [entries, runs, filtering, selected, markOfSource]);

  const openEntry = useCallback((entry: CalendarRow) => go(entry.id), [go]);
  // What the address names is looked up among everything, not only what the marks leave listed.
  const open = openId ? (entries.find((e) => e.id === openId) ?? runs.find((r) => r.id === openId)) : undefined;
  const openSourceRow = open && !isRun(open) ? sourceOf(open) : undefined;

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

  const pill = (showPast: boolean, label: string, Icon: typeof History) => (
    <button
      type="button"
      role="tab"
      aria-selected={past === showPast}
      onClick={() => past !== showPast && go(null, showPast)}
      className={cn(
        'flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium transition-colors',
        past === showPast ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
      )}
      data-testid={showPast ? 'calendar-past' : 'calendar-upcoming'}
    >
      <Icon className="size-3.5" />
      {label}
    </button>
  );

  const listed = rows.some((e) => isPast(e, now) === past);
  const body = loading ? null : listed ? (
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
    <div className="flex h-full flex-col" data-testid="calendar-view">
      <div className="flex shrink-0 items-center gap-2 border-b px-3 py-1.5 max-md:flex-wrap">
        <Button
          className="h-8 px-3 text-xs"
          onClick={() => setCreating(true)}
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
          {pill(false, t`Upcoming`, CalendarDays)}
          {pill(true, t`Past`, History)}
        </div>
        <div
          className="ms-auto flex min-w-0 items-center gap-2"
          role="toolbar"
          aria-label={t`Calendars`}
          data-testid="calendar-sources"
        >
          {flaggedCount > 0 && (
            <ChannelWarningsChip
              sources={flagged}
              specFor={specFor}
              onDelete={setDeleting}
              footer={seeAll}
              label={flaggedCount === 1 ? t`1 calendar needs attention` : t`${flaggedCount} calendars need attention`}
            />
          )}
          <BuiltInMark
            channel={FLOWPAD_CHANNEL}
            label={t`Flowpad — your own events`}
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
            glyph={<AutomationsGlyph />}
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
        <div className={cn('min-w-0 flex-1 overflow-y-auto', openId && 'max-md:hidden')} data-testid="calendar-list">
          {body}
        </div>
        {openId && !loading && (
          <div className="w-full shrink-0 overflow-y-auto border-border p-3 md:w-[420px] md:border-s">
            {open && isRun(open) ? (
              <AutomationRunPanel key={openId} row={open} onClose={() => go(null)} />
            ) : (
              <CalendarEntryPanel
                key={openId}
                entry={open ?? null}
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
          onClose={() => setCreating(false)}
          onCreated={(entryId) => {
            setCreating(false);
            go(entryId, false, NO_MARKS);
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
  const { Base, Badge } = sourceGlyphs(spec, '');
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

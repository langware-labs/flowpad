/**
 * Calendar — the entries of the person's calendar sources, by day: `/dock/calendar[/<entry id>][?view=past]`.
 *
 * Which providers there are is whatever is installed: every driver of the `calendar` family can be added here, and
 * the page names none. Adding one, its setup and its on/off are the data sources' own (`DataSourceDialog`,
 * `openSourceSetup`, `ChannelList`).
 */
import { useCallback, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CalendarDays, History, Plus, RefreshCw, SlidersHorizontal } from 'lucide-react';
import type { DataDriver, DataSource } from '@sdk';
import { cn } from '@src/lib/utils';
import { lucideByName } from '@src/lib/lucide-by-name';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { openSource } from '@src/components/data-sources/data-sources-pointer';
import {
  attentionHeadline,
  attentionReason,
  attentionText,
  markOf,
  needsPerson,
} from '@src/components/data-sources/source-attention';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { pullNow } from '@src/components/data-sources/source-parts';
import {
  calendarChoices,
  isCalendarDriverSpec,
  type SourceChoice,
} from '@src/components/data-sources/use-source-specs';
import { useSourceDelete } from '@src/components/data-sources/use-source-delete';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { openSourceSetup } from '@src/components/setup-wizard/source-setup-store';
import { ChannelList } from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { MARK, MARK_GREYED, ROW_CONTROL } from '@src/components/stream-inbox-view/marks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { ViewType } from '@src/types/ViewType';
import { isPast, type CalendarEntry } from './calendar-entries';
import { CalendarEntryList } from './CalendarEntryList';
import { CalendarEntryPanel } from './CalendarEntryPanel';
import { useCalendarEntries, useCalendarSources, useToday } from './use-calendar';

export function CalendarView() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const past = currentDock?.options?.view === 'past';
  const openId = currentDock?.pointer || null;
  const now = useToday();
  const { specs, specFor, sources, loading: sourcesLoading } = useCalendarSources();
  const { entries, loading: entriesLoading, reading } = useCalendarEntries(sources);
  const sourceOf = (entry: CalendarEntry) => sources.find((s) => s.id === entry.sourceId);
  // The add dialog, and the calendar it opens on when one was pressed.
  const [adding, setAdding] = useState<{ initial?: SourceChoice } | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const { deleting, setDeleting, remove, confirm } = useSourceDelete();

  const loading = sourcesLoading || entriesLoading;
  const go = useCallback(
    (entryId: string | null, showPast = past) =>
      navigation.openDock(DockPointer.forCalendar(entryId, { past: showPast })),
    [navigation, past],
  );
  const openEntry = useCallback((entry: CalendarEntry) => go(entry.id), [go]);
  const open = openId ? entries.find((e) => e.id === openId) : undefined;
  const openSourceRow = open && sourceOf(open);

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

  const listed = entries.some((e) => isPast(e, now) === past);
  const waiting = sources.filter(needsPerson);
  const body = loading ? null : listed ? (
    <CalendarEntryList
      entries={entries}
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
      {sources.length === 0 ? (
        <>
          <Trans>No calendar yet</Trans>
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
        </>
      ) : reading || sources.some((s) => s.isActive && !s.last_synced_at) ? (
        <Trans>Reading your calendar…</Trans>
      ) : waiting.length > 0 ? (
        waiting.map((source) => <WaitingCalendar key={source.id} source={source} spec={specFor(source.provider)} />)
      ) : past ? (
        <Trans>No past entries</Trans>
      ) : (
        <Trans>Nothing coming up</Trans>
      )}
    </div>
  );

  return (
    <div className="flex h-full flex-col" data-testid="calendar-view">
      <div className="flex shrink-0 items-center gap-2 border-b px-3 py-1.5 max-md:flex-wrap">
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
          {sources.map((source) => (
            <CalendarMark key={source.id} source={source} spec={specFor(source.provider)} />
          ))}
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
          {sources.length > 0 && (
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
                  sources={sources}
                  specFor={specFor}
                  onDelete={setDeleting}
                  footer={
                    <button
                      type="button"
                      className="w-full border-t border-border/60 px-3 py-2 text-start text-xs text-primary hover:bg-accent"
                      onClick={() => navigation.openTab(ViewType.DATA_SOURCES)}
                    >
                      {t`See all sources`}
                    </button>
                  }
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
            <CalendarEntryPanel
              key={openId}
              entry={open ?? null}
              source={openSourceRow}
              spec={openSourceRow && specFor(openSourceRow.provider)}
              onClose={() => go(null)}
            />
          </div>
        )}
      </div>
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

/** A calendar that shows nothing until a person acts: what it needs, and the button that gives it. */
function WaitingCalendar({ source, spec }: { source: DataSource; spec: DataDriver | undefined }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const reason = attentionReason(source);
  const name = source.name || source.provider;
  const need = reason?.need?.title || '';
  if (!reason) return null;
  return (
    <div className="flex flex-col items-center gap-3" data-testid="calendar-waiting">
      <span>{need ? t`${name} needs a ${need} sign-in` : `${name}: ${attentionText(reason)}`}</span>
      <CalendarButton
        iconName={spec?.icon_name || 'CalendarDays'}
        label={source.needsSetup ? t`Set up ${name}` : t`Open ${name}`}
        onClick={() => (source.needsSetup ? openSourceSetup(source) : openSource(navigation, source.id))}
        testId="calendar-set-up"
      />
    </div>
  );
}

/** One calendar in the toolbar: press it for its setup while that is missing, else for its page. */
function CalendarMark({ source, spec }: { source: DataSource; spec: DataDriver | undefined }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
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
      onClick={() => (source.needsSetup ? openSourceSetup(source) : openSource(navigation, source.id))}
      className={cn(
        MARK,
        'bg-background',
        state === 'parked' ? 'border-amber-500/40' : 'border-border',
        state === 'off' && cn('border-dashed', MARK_GREYED),
      )}
      aria-label={label}
      title={label}
      data-testid="calendar-mark"
      data-state={state}
    >
      <IconWithBadge Base={Base} Badge={Badge} className="size-[17px]" />
    </button>
  );
}

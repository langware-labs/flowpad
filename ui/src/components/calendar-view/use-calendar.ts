import { useCallback, useEffect, useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type EntityOpListener, useEntityOps } from '@sdk/react/hooks';
import {
  ExpressionNode,
  Trigger,
  type AutomationOccurrence,
  type DataDriver,
  type DataSource,
  type QueryRequest,
  type ReadProgress,
  type SourceItem,
} from '@sdk';
import { automationKeys } from '@src/hooks/automations/useAutomations';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useOwnedSources } from '@src/components/data-sources/use-owned-sources';
import { isCalendarDriverSpec } from '@src/components/data-sources/use-source-specs';
import { isFinished, useChannelReads } from '@src/components/stream-inbox-view/useChannelReads';
import {
  calendarEntriesRequest,
  dayOf,
  entriesRequest,
  isInvitation,
  runningNow,
  toEntry,
  toRun,
  soonRequest,
  unanswered,
  type AutomationRun,
  type CalendarEntry,
} from './calendar-entries';
import { ANSWER } from './entry-event';
import { isCleared, useMeetingMarks } from './meeting-marks';
import { answerEvent } from './event-invite';

/** The days the calendar shows around today — its runs, and how far Day and Week go: what a calendar source keeps
 *  (`CalendarSource`). */
export const PAST_DAYS = 30;
export const FUTURE_DAYS = 90;
/** How often the runs are asked for again while the page is open: a run that just happened turns "Done". */
const RUNS_POLL_MS = 60_000;

const isCalendar = (_source: DataSource, spec: DataDriver | undefined) => isCalendarDriverSpec(spec);

/** The person's own calendar sources, by name. */
export const useCalendarSources = (options?: { enabled?: boolean }) => useOwnedSources(undefined, isCalendar, options);

/** Whether a finished read may have changed what is stored; one that says it changed nothing did not. */
const changedSomething = ({ result }: ReadProgress): boolean =>
  !result || result.created + result.updated + result.removed > 0;

/** The entries of these calendars, live: all of them, or what `requestOf` (stable) asks for. `reading`: one of them is
 *  being read now. */
export function useCalendarEntries(
  sources: DataSource[],
  requestOf: (sourceIds: string[]) => QueryRequest = calendarEntriesRequest,
) {
  const key = sources
    .map((s) => s.id)
    .sort()
    .join(',');
  const request = useMemo(() => requestOf(key ? key.split(',') : []), [key, requestOf]);
  const { data, isLoading, isError, refetch, hasMore, isLoadingMore, loadMore } = useEntitiesQuery<SourceItem>(
    request,
    {
      enabled: !!key,
    },
  );

  // The list is whole, not a page: what is upcoming is decided from all of it. A failed page waits for the next read.
  useEffect(() => {
    if (hasMore && !isLoadingMore && !isError) void loadMore?.();
  }, [hasMore, isLoadingMore, isError, loadMore, data]);

  // A calendar's first read, and what a read removes, are not announced row by row: ask again when a read that
  // changed something ends. One that had ended before this list was asked for is already in it.
  const reads = useChannelReads(sources);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the moment THIS list was asked for
  const asked = useMemo(() => Date.now(), [request]);
  const ended = Object.values(reads)
    .filter((r) => isFinished(r) && changedSomething(r) && Date.parse(r.ended_at ?? '') >= asked)
    .map((r) => r.run_id)
    .sort()
    .join(',');
  useEffect(() => {
    if (ended) void refetch();
  }, [ended, refetch]);

  const entries = useMemo(
    () => (key ? (data ?? []) : []).map(toEntry).filter((e): e is CalendarEntry => e !== null),
    [data, key],
  );
  return {
    entries,
    // Asking again keeps the list on screen.
    loading: !!key && isLoading && !data,
    reading: Object.values(reads).some((r) => !isFinished(r)),
    refetch,
  };
}

/** The person's automation runs around `today` (local midnight), as rows: what ran, and what will. Read again at once
 *  when a one-time schedule changes: a reminder, a session's callback. */
export function useAutomationRuns(today: Date, options?: { enabled?: boolean }) {
  const from = today.getTime() - PAST_DAYS * 86_400_000;
  const query = useQuery<AutomationOccurrence[], Error>({
    queryKey: [...automationKeys.calendarRuns(), from],
    queryFn: () => Trigger.occurrences(new Date(from), new Date(today.getTime() + FUTURE_DAYS * 86_400_000)),
    refetchInterval: RUNS_POLL_MS,
    enabled: options?.enabled ?? true,
  });
  const client = useQueryClient();
  const onOp = useCallback<EntityOpListener>(
    (_id, op, row) => {
      // A repeating one is written on every run; the poll is enough for those.
      if (op === 'delete' || (row as Partial<Trigger> | undefined)?.sched_trigger_type === 'date')
        void client.invalidateQueries({ queryKey: automationKeys.calendarRuns() });
    },
    [client],
  );
  useEntityOps(Trigger.type, onOp);
  const runs = useMemo(() => (query.data ?? []).map(toRun).filter((r): r is AutomationRun => r !== null), [query.data]);
  return { runs, refetch: query.refetch };
}

/** The entry of the event `eventId` (its iCalendar UID) on the person's own Flowpad calendar, live, with that
 *  calendar; null until it is there. */
export function useOwnEvent(eventId: string) {
  const { sources, specFor } = useCalendarSources();
  const own = useMemo(() => sources.filter((s) => specFor(s.provider)?.own_events), [sources, specFor]);
  const requestOf = useCallback(
    (ids: string[]) =>
      entriesRequest(`calendar:event:${eventId}`, ids, [
        new ExpressionNode({ op: '$EQ', operands: ['data.uid', eventId] }),
      ]),
    [eventId],
  );
  const { entries } = useCalendarEntries(own, requestOf);
  const entry: CalendarEntry | null = entries[0] ?? null;
  const source = entry ? own.find((s) => s.id === entry.sourceId) : undefined;
  return { entry, source, spec: source && specFor(source.provider) };
}

/** How the person answers an invitation, as its calendar takes it; null for an entry that takes no answer from here.
 *  One to a Flowpad event also goes as a reply into the conversation the invitation came in. */
export function useAnswerEvent() {
  const { t } = useLingui();
  return useCallback(
    (entry: CalendarEntry, source: DataSource | undefined, spec: DataDriver | undefined) => {
      if (!source || source.read_only || !spec?.answers_entries || !isInvitation(entry)) return null;
      return async (value: keyof typeof ANSWER, wholeSeries = false): Promise<void> => {
        if (!spec.own_events) return void (await source.answerItem(entry.id, ANSWER[value], wholeSeries));
        const said = { accepted: t`Yes`, tentative: t`Maybe`, declined: t`No` }[value];
        await answerEvent(source, entry, ANSWER[value], `${said}: ${entry.data.title || t`Untitled event`}`);
      };
    },
    [t],
  );
}

/** What is near on all the person's calendars, live, from one list (`entries`): the invitations not answered, however far
 *  ahead, and the meetings going on at this minute (`now`), the first to end first. */
export function useMeetingsSoon(options?: { enabled?: boolean }) {
  const { sources } = useCalendarSources(options);
  const today = useToday();
  const now = useNow();
  const requestOf = useCallback((ids: string[]) => soonRequest(ids, today), [today]);
  const { entries } = useCalendarEntries(sources, requestOf);
  const marks = useMeetingMarks();
  return useMemo(
    () => ({
      entries,
      unanswered: unanswered(entries, now),
      // One the person dismissed is still on their calendar, and no longer waits for them.
      running: runningNow(entries, now).filter((entry) => !isCleared(entry)),
      now,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `marks` is what `isCleared` reads
    [entries, now, marks],
  );
}

/** This minute, for a page left open: a new value once a minute. */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

/** Today, for a page left open: a new value only once the day changes. */
export function useToday(): Date {
  const [today, setToday] = useState(() => dayOf(new Date()));
  useEffect(() => {
    const timer = window.setInterval(
      () => setToday((held) => (dayOf(new Date()).getTime() === held.getTime() ? held : dayOf(new Date()))),
      60_000,
    );
    return () => window.clearInterval(timer);
  }, []);
  return today;
}

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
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
  runningNow,
  toEntry,
  toRun,
  soonRequest,
  unansweredSoon,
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

/** The person's automation runs around `today` (local midnight), as rows: what ran, and what will. */
export function useAutomationRuns(today: Date, options?: { enabled?: boolean }) {
  const from = today.getTime() - PAST_DAYS * 86_400_000;
  const query = useQuery<AutomationOccurrence[], Error>({
    queryKey: [...automationKeys.calendarRuns(), from],
    queryFn: () => Trigger.occurrences(new Date(from), new Date(today.getTime() + FUTURE_DAYS * 86_400_000)),
    refetchInterval: RUNS_POLL_MS,
    enabled: options?.enabled ?? true,
  });
  const runs = useMemo(() => (query.data ?? []).map(toRun).filter((r): r is AutomationRun => r !== null), [query.data]);
  return { runs, refetch: query.refetch };
}

/** The entry of the event `eventId` (its iCalendar UID) on the person's own Flowpad calendar, live, with that
 *  calendar; null until it is there. */
export function useOwnEvent(eventId: string): { entry: CalendarEntry | null; source: DataSource | null } {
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
  const entry = entries[0] ?? null;
  return { entry, source: (entry && own.find((s) => s.id === entry.sourceId)) || null };
}

/** Answering an invitation to a Flowpad event: on the person's own calendar, and as a reply in the conversation
 *  the invitation came in. */
export function useAnswerEvent() {
  const { t } = useLingui();
  return useCallback(
    (source: DataSource, entry: CalendarEntry, value: keyof typeof ANSWER) => {
      const said = { accepted: t`Yes`, tentative: t`Maybe`, declined: t`No` }[value];
      const title = entry.data.title || t`Untitled event`;
      return answerEvent(source, entry, ANSWER[value], `${said}: ${title}`);
    },
    [t],
  );
}

/** The meetings of the next days over all the person's calendars, live, from one list (`entries`): how many of them the
 *  person has not answered, and the ones going on at this minute (`now`), the first to end first. */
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
      unanswered: unansweredSoon(entries, today).length,
      // One the person dismissed is still on their calendar, and no longer waits for them.
      running: runningNow(entries, now).filter((entry) => !isCleared(entry)),
      now,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `marks` is what `isCleared` reads
    [entries, today, now, marks],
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

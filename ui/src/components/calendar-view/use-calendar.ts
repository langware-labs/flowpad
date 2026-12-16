import { useCallback, useEffect, useMemo, useState } from 'react';
import type { DataDriver, DataSource, QueryRequest, ReadProgress, SourceItem } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useOwnedSources } from '@src/components/data-sources/use-owned-sources';
import { isCalendarDriverSpec } from '@src/components/data-sources/use-source-specs';
import { isFinished, useChannelReads } from '@src/components/stream-inbox-view/useChannelReads';
import {
  calendarEntriesRequest,
  dayOf,
  toEntry,
  unansweredToday,
  unansweredTodayRequest,
  type CalendarEntry,
} from './calendar-entries';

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
  };
}

/** How many of today's meetings the person has not answered, over all their calendars, live. */
export function useUnansweredToday(options?: { enabled?: boolean }): number {
  const { sources } = useCalendarSources(options);
  const today = useToday();
  const requestOf = useCallback((ids: string[]) => unansweredTodayRequest(ids, today), [today]);
  const { entries } = useCalendarEntries(sources, requestOf);
  return useMemo(() => unansweredToday(entries, today), [entries, today]);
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

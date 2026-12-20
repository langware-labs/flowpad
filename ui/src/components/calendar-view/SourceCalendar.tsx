/** One calendar source's upcoming entries, on its own page; pressing one opens it on the Calendar page. */
import { useCallback, useMemo } from 'react';
import { Trans } from '@lingui/react/macro';
import type { DataDriver, DataSource } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { isPast, type CalendarRow } from './calendar-entries';
import { CalendarEntryList } from './CalendarEntryList';
import { useCalendarEntries, useToday } from './use-calendar';

export function SourceCalendar({ source, spec }: { source: DataSource; spec: DataDriver | null | undefined }) {
  const { navigation } = useDockNavigation();
  const now = useToday();
  const sources = useMemo(() => [source], [source]);
  const { entries, loading } = useCalendarEntries(sources);
  const onOpen = useCallback(
    (entry: CalendarRow) => navigation.openDock(DockPointer.forCalendar(entry.id, { view: 'upcoming' })),
    [navigation],
  );
  if (loading) return null;
  return (
    <div className="min-h-[24rem] flex-1 overflow-y-auto rounded-lg border border-border" data-testid="source-calendar">
      {entries.some((e) => !isPast(e, now)) ? (
        <CalendarEntryList entries={entries} now={now} past={false} specOf={() => spec ?? undefined} onOpen={onOpen} />
      ) : (
        <p className="p-4 text-sm text-muted-foreground">
          <Trans>Nothing coming up</Trans>
        </p>
      )}
    </div>
  );
}

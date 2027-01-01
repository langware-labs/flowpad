import { useCallback, useEffect, useMemo, useState } from 'react';
import type { DataSource, ReadProgress } from '@sdk';
import { useOnTag } from '@sdk/react/hooks';

/** The reads that finish a read, whatever way it ended. */
export const FINISHED_STAGES: ReadonlySet<string> = new Set(['done', 'failed', 'stopped']);

export const isFinished = (read: ReadProgress | null | undefined): boolean => !!read && FINISHED_STAGES.has(read.stage);

/**
 * Each channel's running read, or how its last one ended (`ingest.read_progress`), by source id.
 *
 * Seeded once per channel from `readStatus()` — a page opened mid-read shows it — and kept live by the
 * engine's `ingest.<provider>.sync.progress` events, which carry the whole value on every stage and page.
 * Nothing is polled.
 */
export function useChannelReads(sources: DataSource[]): Record<string, ReadProgress> {
  const [reads, setReads] = useState<Record<string, ReadProgress>>({});
  const ids = useMemo(() => new Set(sources.map((source) => source.id).filter(Boolean)), [sources]);
  const idsKey = useMemo(() => [...ids].sort().join(','), [ids]);

  useEffect(() => {
    let live = true;
    for (const source of sources) {
      if (!source.id) continue;
      void source
        .readStatus()
        .then((read) => {
          // A live event that arrived first is newer than this answer: keep it.
          if (live && read) setReads((prev) => (prev[read.source_id] ? prev : { ...prev, [read.source_id]: read }));
        })
        .catch(() => {});
    }
    return () => {
      live = false;
    };
    // The channels by identity, not the array a parent rebuilds every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idsKey]);

  const onProgress = useCallback(
    (event: { data?: unknown }) => {
      const read = event.data as ReadProgress | undefined;
      if (!read?.source_id || !ids.has(read.source_id)) return;
      setReads((prev) => {
        const held = prev[read.source_id];
        // The same run's late event never undoes its end.
        if (held && held.run_id === read.run_id && isFinished(held) && !isFinished(read)) return prev;
        return { ...prev, [read.source_id]: read };
      });
    },
    [ids],
  );
  useOnTag('ingest.*.sync.progress', onProgress);
  return reads;
}

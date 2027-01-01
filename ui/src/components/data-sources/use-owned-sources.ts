import { useMemo } from 'react';
import { TypeId, User, type DataDriver, type DataSource } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useContext } from '@src/hooks/useContext';
import { ownerOf } from '@src/components/stream-inbox-view/channel-owner';
import { sourcesQuery, useSourceSpecs } from './use-source-specs';

const NONE: DataSource[] = [];

/** One owner's sources that `accepts` takes, by name, with the specs to draw them (ONE subscription per mount).
 *  `owner` undefined: the local user — whose rows may name no owner at all. `accepts` must be stable. */
export function useOwnedSources(
  owner: TypeId | null | undefined,
  accepts: (source: DataSource, spec: DataDriver | undefined) => boolean,
  options?: { enabled?: boolean },
) {
  const { specs, specFor, loading: specsLoading } = useSourceSpecs(options);
  // `localUser.id`, not `userTypeId`: that alias is the `@local` pointer, and rows carry the user's real id.
  const { localUser } = useContext();
  const { data: all = NONE, isLoading } = useEntitiesQuery<DataSource>(sourcesQuery, options);
  const localKey = localUser?.id ? new TypeId(User.type, localUser.id).toString() : '';
  const ownerKey = owner === undefined ? localKey : (owner?.toString() ?? '');
  const sources = useMemo(
    () =>
      ownerKey
        ? all
            .filter((s) => (ownerOf(s) ?? localKey) === ownerKey && accepts(s, specFor(s.provider)))
            .sort((a, b) => (a.name || a.provider).localeCompare(b.name || b.provider))
        : NONE,
    [all, specFor, ownerKey, localKey, accepts],
  );
  // Until both lists land, `sources` is empty for want of data, not for want of sources.
  return { specs, specFor, sources, loading: specsLoading || isLoading };
}

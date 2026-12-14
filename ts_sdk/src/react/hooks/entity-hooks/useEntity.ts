import { APIEntity, dataManager } from '../../../APIEntity';
import { ApiError } from '../../../ApiResponse';
import { TypeId } from '../../../models/TypeId';
import { useCallback, useMemo, useRef, useSyncExternalStore } from 'react';
import { useEntityOptions, UseEntityResult } from './types';
import { useWatch } from './useWatch';

type EntityQueryState<T> = {
  data: T | null | undefined;
  isLoading: boolean;
  isFetching: boolean;
  error: ApiError | null;
  isError: boolean;
  isSuccess: boolean;
  notFound: boolean;
};

/** The state a target starts in. A target the cache already holds starts READY with it: the
 *  subscribe below runs only after commit, so starting `undefined` here rendered every cached
 *  target as missing for one commit — a list row whose latest-message pointer moved to a known
 *  message vanished and came back. */
function initialState<T>(typeId: TypeId | null, enabled: boolean): EntityQueryState<T> {
  const cached = typeId && enabled ? (dataManager.getByTypeIdFromCache(typeId) as T | null) : null;
  if (cached) {
    return { data: cached, isLoading: false, isFetching: false, error: null, isError: false, isSuccess: true, notFound: false };
  }
  return {
    data: typeId && enabled ? undefined : null,
    isLoading: !!(typeId && enabled),
    isFetching: false,
    error: null,
    isError: false,
    isSuccess: false,
    notFound: false,
  };
}

export function useEntity<T extends APIEntity<T>>(
  typeId: TypeId | null,
  options?: useEntityOptions<T>,
): UseEntityResult<T> {
  const { watch, query, enabled = true } = options || {};
  const queryJsonStringified = JSON.stringify(query);

  // A TypeId/query switch must never expose the previous entity for even one
  // render. Consumers commonly key dependent queries from the new TypeId; a
  // stale entity here can otherwise populate that new cache key with bytes from
  // the old target (for example, rapid Wiki word navigation).
  //
  // Keep subscribed state keyed by `inputKey` and never mutate `storeRef`
  // during render: React Router v7 wraps navigations in `React.startTransition`,
  // so mutating a shared snapshot ref during an uncommitted transition render
  // clobbers the committed `useSyncExternalStore` snapshot, triggering tearing
  // checks that abort and restart the transition.
  const inputKey = `${enabled}:${typeId?.type ?? ''}:${typeId?.id ?? ''}:${queryJsonStringified}`;

  const fallbackSnapshot = useMemo(
    () => initialState<T>(typeId, enabled),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [inputKey],
  );

  // Latest subscribed/fetched snapshot for a committed inputKey.
  const storeRef = useRef<{ key: string; snapshot: EntityQueryState<T> } | null>(null);

  // Ref to the useSyncExternalStore notify callback so refetch() can trigger re-renders
  const notifyRef = useRef<(() => void) | null>(null);

  // Subscribe function for useSyncExternalStore
  const subscribe = useCallback(
    (callback: () => void) => {
      notifyRef.current = callback;
      if (!typeId || !enabled) {
        // When disabled or no typeId, record the non-loading null state for this key.
        // Reuse fallbackSnapshot when it already matches so commit does not force a redundant render.
        const nullSnapshot =
          fallbackSnapshot.data === null && !fallbackSnapshot.isLoading && !fallbackSnapshot.isFetching
            ? fallbackSnapshot
            : {
                data: null,
                isLoading: false,
                isFetching: false,
                error: null,
                isError: false,
                isSuccess: false,
                notFound: false,
              };
        const changed = storeRef.current?.key !== inputKey || storeRef.current.snapshot !== nullSnapshot;
        storeRef.current = { key: inputKey, snapshot: nullSnapshot };
        if (changed && nullSnapshot !== fallbackSnapshot) {
          callback();
        }
        return () => {};
      }

      const currentSnapshot = storeRef.current?.key === inputKey ? storeRef.current.snapshot : fallbackSnapshot;

      // Set loading state immediately when subscribing — unless the cache already answers
      // (`initialState`), which `initialize` confirms without a fetch.
      if (currentSnapshot.data === undefined) {
        storeRef.current = {
          key: inputKey,
          snapshot: {
            data: undefined,
            isLoading: true,
            isFetching: true,
            error: null,
            isError: false,
            isSuccess: false,
            notFound: false,
          },
        };
        callback(); // Trigger re-render immediately with loading state
      } else {
        storeRef.current = { key: inputKey, snapshot: currentSnapshot };
      }

      let unsubscribe: (() => void) | undefined;
      let cancelled = false;

      // Async initialization
      const initialize = async () => {
        try {
          // Check cache first to avoid unnecessary API calls
          const cachedEntity = dataManager.getByTypeIdFromCache<T>(typeId);
          if (cachedEntity) {
            if (cancelled) return;
            const prev = storeRef.current?.key === inputKey ? storeRef.current.snapshot : null;
            if (prev && prev.data === cachedEntity && prev.isSuccess && !prev.isLoading && !prev.isFetching) {
              // Already showing the cached entity from initialState; keep same snapshot ref.
            } else {
              storeRef.current = {
                key: inputKey,
                snapshot: {
                  data: cachedEntity,
                  isLoading: false,
                  isFetching: false,
                  error: null,
                  isError: false,
                  isSuccess: true,
                  notFound: false,
                },
              };
              callback();
            }
          } else {
            // Only fetch from API if not in cache
            const entity = await dataManager.getByTypeId<T>(typeId, query);
            if (cancelled) return;
            // A null result with the ref flagged not-found is a terminal 404 —
            // the entity has no local row. Surface it as ``notFound`` (not an
            // error) so consumers can render an "unavailable" state, and so the
            // store's negative cache keeps us from re-fetching on every render.
            const notFound = entity === null && dataManager.isNotFound(typeId);
            storeRef.current = {
              key: inputKey,
              snapshot: {
                data: entity,
                isLoading: false,
                isFetching: false,
                error: null,
                isError: false,
                isSuccess: true,
                notFound,
              },
            };
            callback();
          }

          // Subscribe to updates from data manager
          unsubscribe = dataManager.subscribe<T>(typeId, (updatedEntity) => {
            if (cancelled) return;
            // Always create a new snapshot object since entity object reference doesn't change
            storeRef.current = {
              key: inputKey,
              snapshot: {
                data: updatedEntity,
                isLoading: false,
                isFetching: false,
                error: null,
                isError: false,
                isSuccess: true,
                notFound: false,
              },
            };
            callback(); // Trigger re-render with updated data
          });
        } catch (err) {
          if (cancelled) return;
          console.error('useEntity.ts: Error fetching entity by type ID:', typeId, err);
          storeRef.current = {
            key: inputKey,
            snapshot: {
              data: null,
              isLoading: false,
              isFetching: false,
              error: err as ApiError,
              isError: true,
              isSuccess: false,
              notFound: false,
            },
          };
          callback(); // Trigger re-render to show error
        }
      };

      void initialize();

      return () => {
        cancelled = true;
        if (unsubscribe) {
          unsubscribe();
        }
      };
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [inputKey, fallbackSnapshot],
  );

  // Pure snapshot function for useSyncExternalStore: never mutates refs during render,
  // and always returns a referentially stable snapshot for this inputKey.
  const getSnapshot = useCallback(
    () => (storeRef.current?.key === inputKey ? storeRef.current.snapshot : fallbackSnapshot),
    [inputKey, fallbackSnapshot],
  );

  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);

  // Refetch function for manual data refresh
  const refetch = useCallback(async () => {
    if (!typeId || !enabled) return;

    const current = storeRef.current?.key === inputKey ? storeRef.current.snapshot : fallbackSnapshot;
    storeRef.current = {
      key: inputKey,
      snapshot: { ...current, isFetching: true, error: null, isError: false },
    };

    // A manual refetch is an explicit retry — drop any terminal 404 marker so
    // the store actually re-hits the network instead of short-circuiting.
    if (dataManager.isNotFound(typeId)) {
      dataManager.invalidateCacheByTypeId(typeId);
    }

    let next: EntityQueryState<T>;
    try {
      // A refetch reads the backend, never the cache: the caller asks because it learned
      // the entity changed (a `projected` tag, a reload button) — and a change that reached
      // it without an entity op left the cached entry stale, which the cache-first
      // `getByTypeId` would hand straight back.
      // `fetchByTypeId` already loads when `query.load` asks for it.
      const entity = (await dataManager.refreshByTypeId(typeId, query)) as T | null;
      const notFound = entity === null && dataManager.isNotFound(typeId);
      next = {
        data: entity,
        isLoading: false,
        isFetching: false,
        error: null,
        isError: false,
        isSuccess: true,
        notFound,
      };
    } catch (err) {
      next = {
        data: null,
        isLoading: false,
        isFetching: false,
        error: err as ApiError,
        isError: true,
        isSuccess: false,
        notFound: false,
      };
    }
    if (storeRef.current?.key !== inputKey) return;
    storeRef.current = { key: inputKey, snapshot: next };
    notifyRef.current?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inputKey, fallbackSnapshot]);

  // Set up watch functionality - only watch if entity is saved
  const entity = state.data;
  const shouldWatch = (watch ?? false) && (entity?.saved ?? false);
  useWatch(typeId, shouldWatch);

  return {
    ...state,
    refetch,
  };
}

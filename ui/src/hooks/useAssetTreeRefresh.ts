import { useCallback, useEffect, useMemo } from 'react';
import { useEntityOps } from '@sdk/react/hooks';
import type { TypeId } from '@sdk';
import { refreshNode } from '@src/components/browseable-tree/refresh-store';
import { viewsOf } from '@src/hooks/use-shown-types';
import { scopeFilterKey, type ScopeFilter } from '@sdk/utils/scope-filter';

/**
 * useAssetTreeRefresh — reactivity only (no state, no decisions).
 *
 * Each asset-type root (assetTypeRoot / markdownFolderRoot) lazy-loads its
 * children once on expand and caches them. Without a live signal a newly
 * created / indexed entity — or the first batch that finishes indexing after
 * the tree mounts — never reaches the already-rendered root, so the list looks
 * empty or stale until a manual refresh. This listens to WS entity ops for
 * every visible type and pings the browseable-tree refresh bus
 * (`refreshNode(rootId)`) so the mounted root re-fetches; a collapsed root is
 * just marked stale and re-fetches on its next expand (see
 * `useBrowseableTree.invalidate`).
 *
 * IMPORTANT: this must stay an entity-op subscription (`useEntityOps`), NOT a
 * `dataManager.watchQuery` per type. A watched query is the wrong tool for a
 * "something changed" ping: it primes by downloading the ENTIRE type corpus
 * (3.3MB / 3-5s for markdown at ~3k docs) and `handleDataOp` re-runs that
 * full corpus fetch on every WS create — the tree only ever consumed the
 * callback tick and discarded the data.
 *
 * rootId mirrors the assetTypeRoot adapter's (now scope-independent) id:
 * `asset-type:<type>`.
 */
export function useAssetTreeRefresh(typeNames: string[], scope: ScopeFilter): void {
  const filterSig = scopeFilterKey(scope);
  const key = typeNames.join(',');
  // Stable identities so useEntityOps doesn't re-subscribe every render.
  const types = useMemo(() => key.split(',').filter(Boolean), [key]);
  const onEntityOp = useCallback((typeId: TypeId) => {
    for (const shown of [typeId.type, ...viewsOf(typeId.type)]) refreshNode(`asset-type:${shown}`);
  }, []);
  useEntityOps(types, onEntityOp);

  // Scope / picker change: the asset-type roots now carry a STABLE id, so a
  // scope change no longer remounts them to pick up the new filter. Ping each
  // visible root instead — an invalidate keeps the existing rows on screen and
  // re-fetches against the current filter (no "Loading…" flash / blink),
  // whereas the old id-remount cleared the subtree first.
  useEffect(() => {
    for (const t of types) refreshNode(`asset-type:${t}`);
  }, [filterSig, types]);
}

/**
 * Module-level refresh bus for BrowseableTree nodes.
 *
 * Adapters live outside React and don't have access to the tree's imperative
 * state. When a tree-relevant side effect happens (e.g. delete from a row's
 * hover toolbar) the caller fires `refreshNode(nodeId)`. The mounted
 * `<BrowseableTree>` is subscribed and re-fetches that node's children — the
 * row disappears (or the tree updates) without resetting expansion state.
 *
 * `nodeId` must match the id the adapter assigned to the node whose children
 * should be re-fetched (typically a root id).
 */

/** `cached`: only what is listed changed, not the disk — an adapter may answer from the walk it already made. */
type RefreshListener = (nodeId: string, cached?: boolean) => void;
const listeners = new Set<RefreshListener>();

export function refreshNode(nodeId: string, cached = false): void {
  for (const fn of listeners) fn(nodeId, cached);
}

export function subscribeRefresh(fn: RefreshListener): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/**
 * React hook for lazy loading system profile resources.
 *
 * Provides easy access to the ResourceManager with auto-fetch, pagination, and invalidation support.
 */

import { useAgentContext } from '@src/components/agent-layout/agent-layout';
import { type SystemProfileEntry, type SystemProfileItem } from '@sdk';
import { useCallback, useEffect, useState } from 'react';
import { notify } from '@src/notifications';
import { useResourceManager } from '../store/resource-manager';

interface UseResourcesOptions {
  limit?: number;
}

interface UseResourcesResult<T> {
  items: T[];
  isLoading: boolean;
  error: string | null;
  hasMore: boolean;
  totalCount: number;
  fetchMore: () => Promise<void>;
  refresh: () => Promise<void>;
  invalidate: () => void;
}

/**
 * Fetches one system profile resource type on mount, cache-first, with paging.
 *
 * @example
 * const { items: hooks, isLoading } = useResources(SystemResourceType.HOOK);
 * const { items, hasMore, fetchMore } = useResources(SystemResourceType.SESSION, { limit: 50 });
 */
// Constraint is the UNION, not the item type: `sessions` is one of the resource
// types this fetches, and claude-session records have no `scope` and nullable
// timestamps — which `SystemProfileEntry` exists to express. The DEFAULT stays
// `SystemProfileItem` so untyped callers infer exactly what they did before.
export function useResources<T extends SystemProfileEntry = SystemProfileItem>(
  resourceType: string,
  options: UseResourcesOptions = {},
): UseResourcesResult<T> {
  const { computeNode } = useAgentContext();
  const { limit = 100 } = options;

  const [items, setItems] = useState<T[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [totalCount, setTotalCount] = useState(0);
  const [offset, setOffset] = useState(0);

  const { setComputeNodeId, getResources, invalidate: storeInvalidate } = useResourceManager();

  // Initialize resource manager with compute node
  useEffect(() => {
    if (computeNode?.id) {
      setComputeNodeId(computeNode.id);
    }
  }, [computeNode?.id, setComputeNodeId]);

  // Fetch resources
  const fetchResources = useCallback(
    async (fetchOffset = 0, append = false) => {
      if (!computeNode?.id) return;

      setIsLoading(true);
      setError(null);

      try {
        const result = await getResources<T>(resourceType, { limit, offset: fetchOffset });

        setItems((prev) => (append ? [...prev, ...result] : result));
        setOffset(fetchOffset + result.length);
        // Note: hasMore and totalCount would ideally come from metadata
        // For now we estimate based on whether we got a full page
        setHasMore(result.length >= limit);
        setTotalCount((prev) => (append ? prev : Math.max(prev, fetchOffset + result.length)));
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Failed to fetch resources';
        setError(message);
        notify.error({
          title: `Failed to load ${resourceType.replace(/_/g, ' ')}`,
          message,
        });
      } finally {
        setIsLoading(false);
      }
    },
    [computeNode?.id, resourceType, limit, getResources],
  );

  // Auto-fetch on mount/params change
  useEffect(() => {
    if (computeNode?.id) {
      void fetchResources(0, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [computeNode?.id, resourceType]);

  const fetchMore = useCallback(async () => {
    await fetchResources(offset, true);
  }, [fetchResources, offset]);

  const refresh = useCallback(async () => {
    setOffset(0);
    await fetchResources(0, false);
  }, [fetchResources]);

  const invalidate = useCallback(() => {
    storeInvalidate(resourceType);
    setItems([]);
    setOffset(0);
    setTotalCount(0);
    setHasMore(false);
  }, [resourceType, storeInvalidate]);

  return { items, isLoading, error, hasMore, totalCount, fetchMore, refresh, invalidate };
}

export { SystemResourceType } from '../store/resource-manager';

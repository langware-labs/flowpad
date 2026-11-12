/**
 * Resource Manager Store for lazy loading system profile resources.
 *
 * Cache-first: once a resource type has been scanned its items are served from the
 * cache until `invalidate(type)` drops them.
 */

import { ActionInfo, dataManager, type SystemProfileEntry } from '@sdk';
import { create } from 'zustand';

const SYSTEM_RESOURCE_PREFIX = 'system_resource_claude_';

/** @example getSystemResourceType('hook') → 'system_resource_claude_hook' */
function getSystemResourceType(simpleName: string): string {
  return `${SYSTEM_RESOURCE_PREFIX}${simpleName}`;
}

/**
 * Enum of all system resource types (prefixed)
 */
export const SystemResourceType = {
  HOOK: getSystemResourceType('hook'),
  MCP_SERVER: getSystemResourceType('mcp_server'),
  PLUGIN: getSystemResourceType('plugin'),
  MARKETPLACE: getSystemResourceType('marketplace'),
  COMMAND: getSystemResourceType('command'),
  AGENT: getSystemResourceType('agent'),
  SKILL: getSystemResourceType('skill'),
  PROJECT: getSystemResourceType('project'),
  SESSION: getSystemResourceType('claude_session'),
  PLAN: getSystemResourceType('plan'),
  TODO_FILE: getSystemResourceType('todo_file'),
  TODO: getSystemResourceType('todo_file'), // Alias for TODO_FILE
  CLAUDE_MD: getSystemResourceType('claude_md'),
  DIRECTORY: getSystemResourceType('directory'),
  GITHUB_REPO: getSystemResourceType('github_repo'),
  IDE_CONNECTION: getSystemResourceType('ide_connection'),
} as const;

export interface ScanParams {
  limit?: number;
  offset?: number;
}

interface ScanResult<T = SystemProfileEntry> {
  items: T[];
  totalCount: number;
  hasMore: boolean;
  resourceType: string;
}

interface CacheEntry<T = SystemProfileEntry> {
  items: T[];
  byId: Map<string, T>; // Fast lookup by id
}

interface ResourceManagerState {
  cache: Map<string, CacheEntry>;
  computeNodeId: string | null;

  setComputeNodeId: (id: string) => void;
  /** Cached items for the type when it was scanned before; otherwise one scan of the compute node. */
  getResources: <T extends SystemProfileEntry>(resourceType: string, params?: ScanParams) => Promise<T[]>;
  /** Drop the type's cached items so the next `getResources` scans again. */
  invalidate: (resourceType: string) => void;
}

// Pending requests map for deduplication (outside store to avoid serialization issues)
const pendingRequests = new Map<string, Promise<ScanResult>>();

export const useResourceManager = create<ResourceManagerState>()((set, get) => ({
  cache: new Map(),
  computeNodeId: null,

  setComputeNodeId: (id: string) => {
    set({ computeNodeId: id });
  },

  getResources: async <T extends SystemProfileEntry>(resourceType: string, params: ScanParams = {}): Promise<T[]> => {
    const state = get();
    const { limit = 100, offset = 0 } = params;

    const cached = state.cache.get(resourceType);
    if (cached) return cached.items as T[];

    // Deduplicate concurrent requests
    const requestKey = JSON.stringify({ resourceType, ...params });
    const pendingRequest = pendingRequests.get(requestKey);
    if (pendingRequest) {
      const result = await pendingRequest;
      return result.items as T[];
    }

    if (!state.computeNodeId) {
      throw new Error('ComputeNode ID not set');
    }

    const fetchPromise = (async (): Promise<ScanResult> => {
      try {
        const actionInfo = new ActionInfo('scan-resources', 'compute_node', state.computeNodeId, 'GET');

        const queryParams: Record<string, string> = { type: resourceType };
        if (limit) queryParams.limit = String(limit);
        if (offset) queryParams.offset = String(offset);

        actionInfo.queryParameters = queryParams;

        const result = await dataManager.callAction<void, ScanResult<T>>(actionInfo);

        // Handle null/undefined result from API
        if (!result || !Array.isArray(result.items)) {
          return { items: [], totalCount: 0, hasMore: false, resourceType };
        }

        return result;
      } finally {
        pendingRequests.delete(requestKey);
      }
    })();

    pendingRequests.set(requestKey, fetchPromise);

    const result = await fetchPromise;

    // Update cache
    set((s) => {
      const newCache = new Map(s.cache);
      let entry = newCache.get(resourceType);
      if (!entry) {
        entry = { items: [], byId: new Map() };
        newCache.set(resourceType, entry);
      }

      // Merge new items (newer wins)
      for (const item of result.items) {
        const existingItem = entry.byId.get(item.id);
        if (!existingItem || (item.modified_at || '') > (existingItem.modified_at || '')) {
          if (existingItem) {
            entry.items = entry.items.filter((i) => i.id !== item.id);
          }
          entry.items.push(item);
          entry.byId.set(item.id, item);
        }
      }

      return { cache: newCache };
    });

    return result.items as T[];
  },

  invalidate: (resourceType: string) => {
    set((s) => {
      const newCache = new Map(s.cache);
      newCache.delete(resourceType);
      return { cache: newCache };
    });
  },
}));

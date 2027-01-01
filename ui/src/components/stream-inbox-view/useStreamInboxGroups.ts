import { Conversation } from '@sdk';
import { subscribeToEntityOps } from '@sdk/FlowSync/entity-ops';
import { isValidEntityId } from '@sdk/models/TypeId';
import { ConnectionManager } from '@sdk/websocket';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo } from 'react';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { fetchStreamInboxGroups, type StreamInboxGroupRequest } from './stream-inbox-api';

export interface StreamInboxGroupRow {
  childCount?: number;
  expanded?: boolean;
  /** A conversation grouped under this one is unread: the row reads as unread. */
  childUnread?: boolean;
  /** The group this row sits in, when it is a child. */
  parentId?: string;
  childPosition?: 'middle' | 'last';
  /** Only a child matched the filter. The parent isn't a bulk action target. */
  contextOnly?: boolean;
}

const expandedIds = (raw = '') => new Set(raw.split(',').filter(isValidEntityId));

/** The grouped page owns membership and order. The SDK still watches the visible conversations. */
export function useStreamInboxGroups(owner: string, filters: Omit<StreamInboxGroupRequest, 'expanded'> | null) {
  const { currentDock, navigation } = useDockNavigation();
  const raw = currentDock?.options?.expanded;
  const expanded = useMemo(() => expandedIds(raw), [raw]);
  const toggle = (id: string) => {
    // A second chip can be pressed while the previous URL is still loading.
    const dock = navigation.here;
    const next = expandedIds(dock.options?.expanded);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    navigation.openDock(dock.withOption('expanded', [...next].sort().join(',') || null));
  };

  const client = useQueryClient();
  const list = JSON.stringify([owner, filters]);
  const key = useMemo(() => ['stream-inbox-groups', list, [...expanded]], [list, expanded]);
  const enabled = !!filters;
  const { data: page, refetch, error } = useQuery({
    queryKey: key,
    enabled,
    queryFn: ({ signal }) => fetchStreamInboxGroups({ ...filters!, expanded: [...expanded] }, signal),
    // Toggling a chip keeps the rest of the list mounted while its child ids arrive.
    placeholderData: (previous, query) => (query?.queryKey[1] === list ? previous : undefined),
    // Keep the ordinary Stream Inbox warm, not a copy of every expansion and search result.
    gcTime: expanded.size || filters?.among ? 0 : undefined,
    staleTime: 0,
    retry: false,
  });

  useEffect(() => {
    if (!enabled) return;
    // Even an off-page or collapsed child can move its parent. Coalesce a burst into
    // one read after the in-flight request, including changes during the first load.
    const query = client.getQueryCache().find({ queryKey: key });
    let queued = false;
    let disposed = false;
    const refresh = () => {
      if (queued) return;
      queued = true;
      void Promise.resolve(query?.promise).catch(() => undefined).then(() => {
        queued = false;
        if (!disposed) void refetch();
      });
    };
    const unsubscribe = subscribeToEntityOps(Conversation.type, refresh);
    const connection = ConnectionManager.getInstance();
    connection.on('on_open', refresh);
    return () => {
      disposed = true;
      unsubscribe();
      connection.off('on_open', refresh);
    };
  }, [client, enabled, key, refetch]);

  const rows = useMemo(() => {
    const rows = new Map<string, StreamInboxGroupRow>();
    for (const group of page?.groups ?? []) {
      const open = expanded.has(group.id);
      rows.set(group.id, { childCount: group.count, expanded: open, contextOnly: !group.matches, childUnread: !!group.unread });
      if (open)
        group.children.forEach((id, index) =>
          rows.set(id, { childPosition: index === group.children.length - 1 ? 'last' : 'middle', parentId: group.id }),
        );
    }
    return rows;
  }, [page, expanded]);
  return { page, rows, toggle, refetch, error };
}

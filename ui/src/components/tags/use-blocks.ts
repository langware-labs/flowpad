import { useCallback, useMemo, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { dataContext, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { useEntityOps, type EntityOpListener } from '@sdk/react/hooks';
import { toTags } from '@sdk/tags/grammar';
import { useContext } from '@src/hooks/useContext';
import { lastEditsSaved } from '@src/hooks/use-markdown-content';
import type { GraphEndpoint } from '../graph-view/graph/loadDepGraph';
import { indexBlocks, type BlockIndex, type PlacedBlock } from './block-index';

/**
 * Read again when a row changes something of what was read (`outdated`): the doc just changed and left is indexed
 * after this opens. One reload at a time, and one more for what changed meanwhile (indexing a folder is a burst).
 */
export function useFollowRows(outdated: (at: GraphEndpoint, row?: object) => boolean, refetch: () => Promise<unknown>) {
  const latest = useRef({ outdated, refetch });
  latest.current = { outdated, refetch };
  const reload = useRef({ running: false, again: false });
  const types = useMemo(() => dataManager.getAllTypeInfos().map((info) => info.type_name), []);
  const onChange = useCallback<EntityOpListener>(({ type, id }, _op, row) => {
    if (!latest.current.outdated({ type, id }, row)) return;
    const state = reload.current;
    state.again = true;
    if (state.running) return;
    state.running = true;
    void (async () => {
      while (state.again) {
        state.again = false;
        await latest.current.refetch();
      }
      state.running = false;
    })();
  }, []);
  useEntityOps(types, onChange);
}

/** Whether a changed row is one the blocks were read from, has blocks now, or gives a missing link its tag. */
function touchesBlocks(index: BlockIndex | undefined, { id }: GraphEndpoint, row?: object): boolean {
  if (index?.docs.has(id)) return true;
  const { statement_doc, tags } = (row ?? {}) as { statement_doc?: { blocks?: unknown[] }; tags?: unknown };
  return !!statement_doc?.blocks?.length || toTags(tags).some((tag) => index?.missing.has(tag));
}

/**
 * The statements blocks of `project` (absent: the open one), kept up to date. A desktop feature, like the tag browser.
 * With `follow: false` it only shows what another reader on screen keeps up to date.
 */
export function useBlocks({ project, follow = true }: { project?: string | null; follow?: boolean } = {}) {
  const open = useContext().project?.id;
  const projectId = project ?? open;
  const query = useQuery({
    queryKey: ['tags', 'blocks', projectId ?? ''],
    queryFn: async () => {
      await lastEditsSaved(); // a link just changed in the doc this was opened from
      const path = `/api/v1/tags/blocks${projectId ? `?project=${encodeURIComponent(projectId)}` : ''}`;
      const answer = await apiClient.get<{ blocks?: PlacedBlock[]; missing?: string[] }>(path);
      return indexBlocks(answer?.blocks ?? [], answer?.missing);
    },
    enabled: follow && dataContext.caps.localFiles,
    staleTime: 0, // it follows changes only while something shows it
    retry: false,
    refetchOnWindowFocus: false,
  });
  useFollowRows((at, row) => follow && touchesBlocks(query.data, at, row), query.refetch);
  return query;
}

import { useQuery } from '@tanstack/react-query';
import { dataContext } from '@sdk';
import apiClient from '@sdk/client';
import { useFollowRows } from '@sdk/react/hooks';
import { toTags } from '@sdk/tags/grammar';
import { useContext } from '@src/hooks/useContext';
import { lastEditsSaved } from '@src/hooks/use-markdown-content';
import type { GraphEndpoint } from '../graph-view/graph/loadDepGraph';
import { indexBlocks, type BlockIndex, type PlacedBlock } from './block-index';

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

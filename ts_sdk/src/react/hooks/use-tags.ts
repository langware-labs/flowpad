import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Tag } from '../../entities/tag';
import { toTags } from '../../tags/grammar';
import { useFollowRows } from './use-follow-rows';

/**
 * The tags of one ontology. `project` is the project a name is written in; absent, they are the person's own. The list
 * is read when this mounts and follows every change of a tag, and a name a thing just got; `count` is as of the last
 * read. They are changed through `Tag`. `everywhere`: the names of all ontologies at once, to find things by.
 */
export function useTags(project?: string | null, everywhere = false) {
  const { data, error, refetch } = useQuery({
    queryKey: ['tags', 'tree', everywhere ? '*' : (project ?? '')],
    queryFn: () => (everywhere ? Tag.everywhere() : Tag.tree(project)),
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const names = useMemo(() => new Set(data?.map((tag) => tag.name)), [data]);
  useFollowRows(({ type }, row) => {
    if (type === Tag.type) return true;
    const { tags, project_id } = (row ?? {}) as { tags?: unknown; project_id?: string | null };
    // A name in another project is another tag.
    return (everywhere || (project_id ?? '') === (project ?? '')) && toTags(tags).some((tag) => !names.has(tag));
  }, refetch);
  return { tags: data, error };
}

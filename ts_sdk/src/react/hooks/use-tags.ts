import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Tag, type TagFields } from '../../entities/tag';
import { toTags } from '../../tags/grammar';
import { useFollowRows } from './use-follow-rows';

/**
 * The tags of one ontology and what can be done with them. `project` is the project a name is written in; absent,
 * they are the person's own. The list is read when this mounts and follows every change of a tag, and a name a thing
 * just got; `count` is as of the last read.
 */
export function useTags(project?: string | null) {
  const { data, error, refetch } = useQuery({
    queryKey: ['tags', 'tree', project ?? ''],
    queryFn: () => Tag.tree(project),
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const names = useMemo(() => new Set(data?.map((tag) => tag.name)), [data]);
  useFollowRows(
    ({ type }, row) =>
      type === Tag.type || toTags((row as { tags?: unknown } | undefined)?.tags).some((tag) => !names.has(tag)),
    refetch,
  );
  const calls = useMemo(
    () => ({
      usage: (name: string) => Tag.usage(name, project),
      define: (name: string, fields?: TagFields) => Tag.define(name, fields, project),
      edit: (name: string, fields: TagFields) => Tag.edit(name, fields, project),
      rename: (name: string, to: string) => Tag.rename(name, to, project),
      remove: (name: string, detach?: boolean) => Tag.remove(name, { project, detach }),
    }),
    [project],
  );
  return { tags: data, error, ...calls };
}

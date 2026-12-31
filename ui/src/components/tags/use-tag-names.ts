import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Tag } from '@sdk/entities/tag';
import { useFollowRows } from '@sdk/react/hooks';
import type { GraphEndpoint } from '../graph-view/graph/loadDepGraph';
import { rowTags } from './tag-browser-model';

type Row = Parameters<typeof rowTags>[0] & { name?: string; uname?: string; asset_ref?: string; project_id?: string };

/** The names `[[name]]` means as a tag in a doc of the project, kept up to date. A page with the same name wins. */
export function useTagNames(projectId: string | null): { names?: ReadonlySet<string>; error: Error | null } {
  const { data, error, refetch } = useQuery({
    queryKey: ['tags', 'names', projectId ?? ''],
    queryFn: () => Tag.names(projectId),
    staleTime: 0, // a tag made while no doc was open
    retry: false,
    refetchOnWindowFocus: false,
  });
  const names = useMemo(() => data && new Set(data), [data]);
  // A changed row matters when it brings a tag not known yet, or is a page that now has a tag's name.
  useFollowRows(({ type }: GraphEndpoint, row?: Row) => {
    if (type === 'tag' || !names) return true;
    if (!row) return type === 'markdown';
    const page = !!row.asset_ref && row.project_id === projectId;
    return (
      (page && (names.has(row.name ?? '') || names.has(row.uname ?? ''))) || rowTags(row).some((tag) => !names.has(tag))
    );
  }, refetch);
  return { names, error };
}

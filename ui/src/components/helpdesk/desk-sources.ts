/** The help-desk channels on this machine: each answers one desk, and an agent owning one is that desk's agent. */
import { useMemo } from 'react';
import { DataSource, QueryRequest } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';

export const HELP_DESK_DRIVER = 'helpdesk';

/** The desk a help-desk source answers: its config names it by id, or as a picked choice `{id, name}`. */
export function deskOf(source: DataSource): string {
  const desk = (source.config as { desk_project_id?: string | { id?: string } }).desk_project_id;
  return typeof desk === 'string' ? desk : (desk?.id ?? '');
}

/** This machine's help-desk sources (`enabled: false` skips the query). */
export function useDeskSources(enabled = true): DataSource[] {
  const request = useMemo(
    () =>
      new QueryRequest({
        type: DataSource.type,
        query: { match: { provider: HELP_DESK_DRIVER } },
        name: 'desk-sources',
      }),
    [],
  );
  const { data = [] } = useEntitiesQuery<DataSource>(request, { enabled });
  return data;
}

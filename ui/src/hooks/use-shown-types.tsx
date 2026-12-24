/**
 * Which rows are shown as another type than the one they are stored as (`TypeInfo.view_of`): a document that
 * holds statements is a `markdown` row shown as Statements.
 *
 * One list for the whole app, read by id or by path when a row renders. A tab and an address hold only an id, a
 * file row only a path, and tree rows are cached, so none of them can carry the answer itself.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { dataContext, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { subscribeToEntityOps } from '@sdk/FlowSync/entity-ops';
import { fieldOf } from '@sdk/FlowSync/query';

interface ShownRow {
  id: string;
  type: string;
  path: string;
  shown_as: string;
}

interface ShownTypes {
  byId: ReadonlyMap<string, string>;
  byPath: ReadonlyMap<string, string>;
}

const NONE: ShownTypes = { byId: new Map(), byPath: new Map() };
const KEY = ['assets', 'shown-types'];
const ShownTypesContext = createContext<ShownTypes>(NONE);

const views = () => dataManager?.getAllTypeInfos?.().filter((info) => info.view_of) ?? [];

/** The types that only show rows of `type`. */
export const viewsOf = (type: string): string[] =>
  views()
    .filter((info) => info.view_of?.type === type)
    .map((info) => info.type_name);

/** What a row of `type` is shown as, from its own data. The backend twin is `SchemaRegistry.shown_type`. */
function shownAs(type: string, row: object): string | null {
  const filled = views().find((info) => {
    if (info.view_of?.type !== type) return false;
    const value: unknown = fieldOf(row, info.view_of.field);
    return Array.isArray(value) && value.length > 0;
  });
  return filled?.type_name ?? null;
}

/** The list after one row changed; the same list when nothing about it did. */
function afterChange(rows: ShownRow[], typeId: { type: string; id: string }, row?: object): ShownRow[] {
  const was = rows.find((r) => r.id === typeId.id);
  const shown_as = row ? shownAs(typeId.type, row) : null;
  const path = (row as { asset_ref?: string } | undefined)?.asset_ref || was?.path || '';
  if (shown_as === (was?.shown_as ?? null) && (!was || was.path === path)) return rows;
  const others = rows.filter((r) => r !== was);
  return shown_as ? [...others, { ...typeId, path, shown_as }] : others;
}

export function ShownTypesProvider({ children }: { children: ReactNode }) {
  const client = useQueryClient();
  // Off on the hub: it holds no local files, and a doc there does not say it has statements.
  const { data } = useQuery({
    queryKey: KEY,
    queryFn: async () => (await apiClient.get<{ shown?: ShownRow[] }>('/assets/shown-types'))?.shown ?? [],
    enabled: dataContext.caps.localFiles,
  });
  const loaded = !!data;
  useEffect(() => {
    if (!loaded) return;
    const stored = [...new Set(views().map((info) => info.view_of!.type))];
    return subscribeToEntityOps(stored, ({ type, id }, _op, row) => {
      client.setQueryData<ShownRow[]>(KEY, (rows) => rows && afterChange(rows, { type, id }, row));
    });
  }, [loaded, client]);
  const shown = useMemo<ShownTypes>(
    () =>
      data?.length
        ? {
            byId: new Map(data.map((r) => [r.id, r.shown_as])),
            byPath: new Map(data.map((r) => [r.path, r.shown_as])),
          }
        : NONE,
    [data],
  );
  return <ShownTypesContext.Provider value={shown}>{children}</ShownTypesContext.Provider>;
}

export const useShownTypes = (): ShownTypes => useContext(ShownTypesContext);

/** Reads the type to SHOW for a row or a file: a doc with statements answers `statement_doc`. */
export function useShownType(): (type: string, at: { id?: string | null; path?: string | null }) => string {
  const { byId, byPath } = useShownTypes();
  return useCallback(
    (type, { id, path }) => (id && byId.get(id)) || (path && byPath.get(path)) || type,
    [byId, byPath],
  );
}

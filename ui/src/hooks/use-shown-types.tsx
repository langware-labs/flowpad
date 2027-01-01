/**
 * Which rows are shown as another type than the one they are stored as (`TypeInfo.view_of`): a document that
 * holds statements is a `markdown` row shown as Statements. And which have an icon of their own (`TypeInfo.icon_field`).
 *
 * Two short lists for the whole app, read by id or by path when a row renders. A tab and an address hold only an id, a
 * file row only a path, and tree rows are cached, so none of them can carry the answer itself.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { dataContext, dataManager, isValidEntityId, TypeId } from '@sdk';
import apiClient from '@sdk/client';
import { subscribeToEntityOps } from '@sdk/FlowSync/entity-ops';
import { fieldOf } from '@sdk/FlowSync/query';

interface ShownRow {
  id: string;
  type: string;
  path: string;
  shown_as: string;
}

/** A row with an icon of its own; `icon_pack` is the pack asset it was drawn in, when it is one of those. */
export interface OwnIcon {
  id: string;
  type: string;
  path: string;
  icon: string;
  icon_pack: string;
  /** The note colour it is drawn in; empty = the colour of the text around it. */
  color: string;
}

interface Lists {
  shown: ShownRow[];
  icons: OwnIcon[];
}

interface ShownTypes {
  byId: ReadonlyMap<string, string>;
  byPath: ReadonlyMap<string, string>;
  iconById: ReadonlyMap<string, OwnIcon>;
  iconByPath: ReadonlyMap<string, OwnIcon>;
}

const NONE: ShownTypes = { byId: new Map(), byPath: new Map(), iconById: new Map(), iconByPath: new Map() };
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

/** The field a type's things keep their own icon in; null when they cannot have one. */
export const iconFieldOf = (type: string): string | null => dataManager?.getTypeInfo?.(type)?.icon_field || null;

/** The field a type's things keep the colour of that icon in; null when it has none of its own. */
export const iconColorFieldOf = (type: string): string | null =>
  dataManager?.getTypeInfo?.(type)?.icon_color_field || null;

/** The own icons after one row changed; the same list when nothing about it did. */
function afterIconChange(rows: OwnIcon[], typeId: { type: string; id: string }, row?: object): OwnIcon[] {
  const was = rows.find((r) => r.id === typeId.id);
  const said = row as Record<string, string | null | undefined> | undefined;
  const icon = said?.[iconFieldOf(typeId.type) ?? ''] || '';
  const icon_pack = said?.icon_pack || '';
  const color = said?.[iconColorFieldOf(typeId.type) ?? ''] || '';
  const path = said?.asset_ref || said?.page || was?.path || '';
  const same = !was || (was.icon_pack === icon_pack && was.path === path && (was.color || '') === color);
  if (icon === (was?.icon ?? '') && same) return rows;
  const others = rows.filter((r) => r !== was);
  return icon ? [...others, { ...typeId, path, icon, icon_pack, color }] : others;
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
    queryFn: async (): Promise<Lists> => {
      const lists = await apiClient.get<Partial<Lists>>('/assets/shown-types');
      return { shown: lists?.shown ?? [], icons: lists?.icons ?? [] };
    },
    enabled: dataContext.caps.localFiles,
  });
  const loaded = !!data;
  useEffect(() => {
    if (!loaded) return;
    const own = (dataManager?.getAllTypeInfos?.() ?? []).filter((info) => info.icon_field).map((i) => i.type_name);
    const stored = [...new Set([...views().map((info) => info.view_of!.type), ...own])];
    return subscribeToEntityOps(stored, ({ type, id }, _op, row) => {
      client.setQueryData<Lists>(KEY, (lists) => {
        if (!lists) return lists;
        const shown = afterChange(lists.shown, { type, id }, row);
        const icons = afterIconChange(lists.icons, { type, id }, row);
        return shown === lists.shown && icons === lists.icons ? lists : { shown, icons };
      });
    });
  }, [loaded, client]);
  const shown = useMemo<ShownTypes>(
    () =>
      data?.shown.length || data?.icons.length
        ? {
            byId: new Map(data.shown.map((r) => [r.id, r.shown_as])),
            byPath: new Map(data.shown.map((r) => [r.path, r.shown_as])),
            iconById: new Map(data.icons.map((r) => [r.id, r])),
            iconByPath: new Map(data.icons.map((r) => [r.path, r])),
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

/** The hub has no list of own icons: there a thing that is loaded says it itself. */
function loadedIcon(type?: string, id?: string | null): OwnIcon | null {
  const field = type && !dataContext.caps.localFiles && iconFieldOf(type);
  if (!field || !id || !isValidEntityId(id)) return null;
  const row = dataManager.getByTypeIdFromCache(new TypeId(type, id)) as Record<string, string | null> | null;
  const icon = row?.[field === 'icon' ? '_icon' : field]; // `icon` itself answers with the type's when it has none
  return icon ? { id, type, path: '', icon, icon_pack: '', color: row[iconColorFieldOf(type) ?? ''] || '' } : null;
}

/** Reads the icon a row or a file has of its own; null when it shows its type's. */
export function useOwnIcon(): (at: { type?: string; id?: string | null; path?: string | null }) => OwnIcon | null {
  const { iconById, iconByPath } = useShownTypes();
  return useCallback(
    ({ type, id, path }) => (id && iconById.get(id)) || (path && iconByPath.get(path)) || loadedIcon(type, id),
    [iconById, iconByPath],
  );
}

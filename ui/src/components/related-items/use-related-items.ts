import { useCallback, useEffect, useRef, useState } from 'react';
import { TypeId, dataManager, type AnyEntity } from '@sdk';
import { onContextChanged, type ContextRelation } from '@sdk/types/context-relation';
import { useEntity } from '@src/hooks/entity-hooks';
import { dockPointerForTypeId } from '@src/navigation/entity-pointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

async function readRows(target: string, exclude: string[]): Promise<ContextRelation[]> {
  const entity = await dataManager.getByTypeId<AnyEntity>(new TypeId(target));
  const rows = (await entity?.getContextRelations({ exclude })) ?? [];
  // An entity nothing names (an untitled session) goes by the start of its id.
  return rows.map((row) => ({ ...row, name: row.name || new TypeId(row.typeid).id.slice(0, 8) }));
}

/**
 * What an entity is linked to, in both directions, read while `enabled` and again whenever a link is added or
 * removed. `rows` is null until the first answer; `exclude` leaves types out before the backend cuts a long list.
 */
export function useRelatedItems(
  typeId: TypeId,
  { enabled = true, exclude = [] }: { enabled?: boolean; exclude?: readonly string[] } = {},
) {
  const { navigation } = useDockNavigation();
  const [rows, setRows] = useState<ContextRelation[] | null>(null);
  const [failed, setFailed] = useState(false);
  const target = typeId.toString();
  const excluded = exclude.join(',');
  const wanted = useRef({ target, excluded });
  wanted.current = { target, excluded };
  const reading = useRef({ running: false, again: false });
  // Watched, or the backend does not say that a link was added or removed.
  useEntity(enabled ? typeId : null, { watch: true });

  // One read at a time, and one more for what changed meanwhile: a save can link several things at once.
  const reload = useCallback(async () => {
    const state = reading.current;
    state.again = true;
    if (state.running) return;
    state.running = true;
    while (state.again) {
      state.again = false;
      const asked = wanted.current;
      const found = await readRows(asked.target, asked.excluded.split(',').filter(Boolean)).catch((err) => {
        console.error('[useRelatedItems] context-relations failed', err);
        return null;
      });
      if (asked.target !== wanted.current.target) continue;
      if (found) setRows(found);
      setFailed(!found);
    }
    state.running = false;
  }, []);

  // Another entity, or a list opened again, starts empty; another filter keeps the rows until the new ones are here.
  useEffect(() => {
    if (!enabled) return;
    setRows(null);
    setFailed(false);
  }, [enabled, target]);

  useEffect(() => {
    if (!enabled) return;
    void reload();
    return onContextChanged(new TypeId(target), () => void reload());
  }, [enabled, target, excluded, reload]);

  const open = useCallback(
    async (row: ContextRelation) => {
      const pointer = await dockPointerForTypeId(new TypeId(row.typeid));
      if (pointer) navigation.openDock(pointer);
    },
    [navigation],
  );

  return { rows, failed, reload, open };
}

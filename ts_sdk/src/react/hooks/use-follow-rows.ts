import { useCallback, useMemo, useRef } from 'react';
import { dataManager } from '../../APIEntity';
import { useEntityOps, type EntityOpListener } from './use-entity-ops';

/**
 * Read again when a row changes something of what was read (`outdated`): a doc just changed and left is indexed
 * after this opens. One reload at a time, and one more for what changed meanwhile (indexing a folder is a burst).
 */
export function useFollowRows(
  outdated: (at: { type: string; id: string }, row?: object) => boolean,
  refetch: () => Promise<unknown>,
) {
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

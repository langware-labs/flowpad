import { dataManager } from '../../../APIEntity';
import { TypeId } from '../../../models/TypeId';
import { releaseWhenWatched } from '../../../process/watch-lease';
import { useEffect } from 'react';

export function useWatch(typeId: TypeId | null, enabled: boolean = true) {
  // Callers build the id in render: one watch per entity, not one per render.
  const key = typeId ? typeId.toString() : '';
  useEffect(() => {
    if (!enabled || !typeId) return;

    const watching = dataManager.watch(typeId);

    return () => {
      setTimeout(() => releaseWhenWatched(watching), 100);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` is `typeId`
  }, [enabled, key]);
}

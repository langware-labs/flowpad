import { useMemo } from 'react';
import { useEntity } from '@src/hooks/entity-hooks';
import { contentAssetTargetForDock } from '@src/navigation/content-asset-dock';
import type { DockPointer } from '@src/navigation/DockPointer';

/** The file a document dock shows: named by its address, or, for a document addressed by id, by its entity. */
export function useDocPath(dock: DockPointer | null | undefined): string | undefined {
  const target = useMemo(() => (dock ? contentAssetTargetForDock(dock) : null), [dock]);
  const typeId = dock && target && !target.path ? dock.targetTypeId : null;
  const entity = useEntity(typeId).data as { asset_ref?: string | null } | null | undefined;
  return target?.path || entity?.asset_ref || undefined;
}

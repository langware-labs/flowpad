import { useMemo } from 'react';
import { dataManager, TypeId, Wizard } from '@sdk';
import { isFolderShape } from '@sdk/FlowSync/schema';
import { useEntity } from '@sdk/react/hooks';
import { useQuery } from '@tanstack/react-query';

import { recordContentRef } from '@src/components/assets/editor/AssetEditorRouter';
import { WizardViewer } from './WizardViewer';

export default function WizardPopupHost({ typeIdStr }: { typeIdStr: string }) {
  const typeId = useMemo(() => new TypeId(typeIdStr), [typeIdStr]);
  const { data: wizard } = useEntity<Wizard>(typeId, { watch: true });
  // The entity owns its content layout: `record()` carries the path and the filesystem authority.
  const { data: record } = useQuery({
    queryKey: ['asset-record-refs', 'local', typeIdStr],
    queryFn: () => wizard!.record({ hubReflect: false }),
    enabled: !!wizard,
  });
  const fsRef = useMemo(
    () =>
      record?.mainRef
        ? recordContentRef(record.mainRef, isFolderShape(dataManager.getTypeInfo(Wizard.type)?.shape))
        : null,
    [record],
  );
  if (!wizard || !fsRef) return null;
  return <WizardViewer fsRef={fsRef} wizard={wizard} presentation="popup" />;
}

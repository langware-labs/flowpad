import { lazy, useMemo, type ComponentType } from 'react';
import { Trans } from '@lingui/react/macro';
import { FSRef } from '@sdk';
import { useDownloadUrl } from '@src/hooks/use-download-url';
import { EDITOR_MODULES } from '../editor-modules';
import type { OfficeAssetEditorProps } from './OfficeAssetEditor';

/** The Office editors by format, which is also their editor name in a URL. Each loads when first shown. */
export const OFFICE_EDITORS: Record<string, ComponentType<OfficeAssetEditorProps> | undefined> = {
  docx: lazy(() => EDITOR_MODULES.docx().then((m) => ({ default: m.DocxAssetEditor }))),
  pptx: lazy(() => EDITOR_MODULES.pptx().then((m) => ({ default: m.PptxAssetEditor }))),
};

/** Any Office file by its path, with no record behind it. */
export function OfficePathEditor({ path, Editor }: { path: string; Editor: ComponentType<OfficeAssetEditorProps> }) {
  const { subPath, typeId, revision } = useDownloadUrl(path);
  const fsRef = useMemo(() => (typeId ? new FSRef(subPath, typeId) : null), [subPath, typeId]);
  if (!fsRef) {
    return (
      <div className="p-6 text-sm">
        <Trans>Could not open this document: {path}</Trans>
      </div>
    );
  }
  return <Editor key={path} fsRef={fsRef} reloadKey={revision} />;
}

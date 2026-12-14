import { lazy, Suspense, useCallback } from 'react';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { closeFilePreview, useFilePreviewStore, type FilePreviewTarget } from './file-preview';

const FilePreviewSheet = lazy(() =>
  import('./FilePreviewSheet').then((m) => ({ default: m.FilePreviewSheet })),
);

/**
 * Global host for `openFilePreview(target)`. Mounted once near the app root
 * (App.tsx, next to WikiModalRoot) — the global-overlay convention documented
 * in docs/wikitip.md.
 *
 * Owns "Open in editor" too — the sheet itself stays presentation-only.
 */
export function FilePreviewRoot() {
  const target = useFilePreviewStore((s) => s.payload);
  const close = closeFilePreview;
  const { navigation } = useDockNavigation();

  const openInEditor = useCallback(
    (t: FilePreviewTarget) => {
      close();
      navigation.openMachinePath(t.path, t.typeId, { line: t.line });
    },
    [navigation, close],
  );

  if (!target) return null;

  return (
    <Suspense fallback={null}>
      <FilePreviewSheet target={target} onClose={close} onOpen={openInEditor} />
    </Suspense>
  );
}

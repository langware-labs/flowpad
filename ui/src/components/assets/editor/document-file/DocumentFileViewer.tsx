import { lazy, useCallback, useEffect, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import type { DocumentFile, FSRef } from '@sdk';
import { AssetEditorHeader } from '../AssetEditorHeader';
import { EDITOR_MODULES } from '../editor-modules';
import { entityReloadKey } from '@src/utils/entity-reload-key';
import { basename, dirname } from '@src/components/asset-manager/asset-row-helpers';

const DocxAssetEditor = lazy(() => EDITOR_MODULES.docx().then((m) => ({ default: m.DocxAssetEditor })));

interface DocumentFileViewerProps {
  /** FSRef to the .docx / .txt file. */
  fsRef: FSRef;
  /** Resolved backing entity (from EntityResolutionGate). */
  documentFile: DocumentFile;
}

/** Picks what opens a document file by its format: the Word editor or the text view.
 *  Both re-read when the entity's `updated_date` moves (the file changed on disk). */
export function DocumentFileViewer({ fsRef, documentFile }: DocumentFileViewerProps) {
  const reloadKey = entityReloadKey((documentFile as { updated_date?: unknown }).updated_date);
  if (documentFile.format !== 'docx') return <TextFileView fsRef={fsRef} reloadKey={reloadKey} />;
  return (
    <DocxAssetEditor
      key={fsRef.path}
      fsRef={fsRef}
      reloadKey={reloadKey}
      onUserEdit={() => documentFile.markEdit()}
    />
  );
}

/** Read-only view of a .txt file. */
function TextFileView({ fsRef, reloadKey }: { fsRef: FSRef; reloadKey: ReturnType<typeof entityReloadKey> }) {
  const path = fsRef.path;
  const [content, setContent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    fsRef
      .read()
      .then((c) => !cancelled && setContent(c))
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      cancelled = true;
    };
  }, [fsRef, reloadKey]);
  const onOpenExternal = useCallback(() => void fsRef.open(), [fsRef]);
  const onRevealInFinder = useCallback(() => void fsRef.open({ select: true }), [fsRef]);

  return (
    <div className="flex h-full w-full flex-col" data-testid="document-file-viewer">
      <AssetEditorHeader
        fileName={basename(path)}
        dirPath={dirname(path)}
        sourcePath={path}
        onOpenExternal={onOpenExternal}
        onRevealInFinder={onRevealInFinder}
        actions={
          <span className="rounded bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">
            <Trans>Read-only</Trans>
          </span>
        }
      />
      <div className="min-h-0 flex-1 overflow-auto">
        {error ? (
          <div className="p-6 text-sm text-destructive">
            <Trans>Could not open this document: {error}</Trans>
          </div>
        ) : content === null ? (
          <div className="p-6 text-sm text-muted-foreground">
            <Trans>Loading…</Trans>
          </div>
        ) : (
          <pre className="mx-auto max-w-3xl whitespace-pre-wrap break-words px-8 py-6 font-sans text-sm">
            {content}
          </pre>
        )}
      </div>
    </div>
  );
}

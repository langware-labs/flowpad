import { useCallback, useMemo, useRef, useState } from 'react';
import { MessageSquare } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { FSRef } from '@sdk';
import { basename, dirname } from '@src/components/asset-manager/asset-row-helpers';
import { Badge } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { useDownloadUrl } from '@src/hooks/use-download-url';
import { AssetEditorHeader } from '../AssetEditorHeader';
import { useAssetReadOnly } from '../read-only';
import type { DocxReview } from './docx-comments';
import { DocxFileEditor, type DocxFileEditorHandle } from './DocxFileEditor';

interface DocxAssetEditorProps {
  fsRef: FSRef;
  /** Moves when the file changed on disk. */
  reloadKey: string | number | undefined;
  onUserEdit?: () => void;
}

/** The Word editor with its header: comments, Save, and what this editor cannot show. */
export function DocxAssetEditor({ fsRef, reloadKey, onUserEdit }: DocxAssetEditorProps) {
  const { t } = useLingui();
  const path = fsRef.path;
  const readOnly = useAssetReadOnly();
  const editorRef = useRef<DocxFileEditorHandle | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [review, setReview] = useState<DocxReview | null>(null);
  // null until the person chooses: a document that has comments then shows them.
  const [commentsChoice, setCommentsChoice] = useState<boolean | null>(null);
  const count = review?.threads.filter((thread) => !thread.resolved).length ?? 0;
  const commentsOpen = commentsChoice ?? count > 0;

  const onOpenExternal = useCallback(() => void fsRef.open(), [fsRef]);
  const onRevealInFinder = useCallback(() => void fsRef.open({ select: true }), [fsRef]);

  return (
    <div className="flex h-full w-full flex-col">
      <AssetEditorHeader
        fileName={basename(path)}
        dirPath={dirname(path)}
        sourcePath={path}
        dirty={dirty}
        onOpenExternal={onOpenExternal}
        onRevealInFinder={onRevealInFinder}
        actions={
          <>
            {review?.hasTrackedChanges && (
              <Badge
                variant="secondary"
                className="px-1.5 text-[11px] font-medium"
                title={t`Deleted text is kept in the file but not shown here. Open it in Word to accept or reject the changes.`}
                data-testid="docx-tracked-changes"
              >
                <Trans>Has tracked changes</Trans>
              </Badge>
            )}
            {saveError && (
              <span
                className="max-w-64 truncate rounded border border-destructive bg-destructive/10 px-1.5 text-xs"
                title={saveError}
                data-testid="docx-save-error"
              >
                <Trans>Save failed: {saveError}</Trans>
              </span>
            )}
            <Button
              variant="ghost"
              size="sm"
              className="h-6 flex-shrink-0 gap-1 px-2"
              aria-pressed={commentsOpen}
              onClick={() => setCommentsChoice(!commentsOpen)}
              data-testid="docx-comments-toggle"
            >
              <MessageSquare className="h-3.5 w-3.5" />
              <Trans>Comments</Trans>
              {count > 0 && <span className="text-muted-foreground">{count}</span>}
            </Button>
            {readOnly ? (
              <Badge variant="secondary" className="px-1.5 text-[11px] font-medium">
                <Trans>Read-only</Trans>
              </Badge>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                className="h-6 flex-shrink-0 px-2"
                onClick={() => void editorRef.current?.save()}
                disabled={!dirty}
                data-testid="docx-save"
              >
                <Trans>Save</Trans>
              </Button>
            )}
          </>
        }
      />
      <div className="min-h-0 flex-1">
        <DocxFileEditor
          ref={editorRef}
          fsRef={fsRef}
          reloadKey={reloadKey}
          readOnly={readOnly}
          commentsOpen={commentsOpen}
          onCommentsOpenChange={setCommentsChoice}
          onDirtyChange={setDirty}
          onUserEdit={onUserEdit}
          review={review}
          onReview={setReview}
          onSaveError={setSaveError}
        />
      </div>
    </div>
  );
}

/** Any .docx by its path, with no record behind it. */
export function DocxPathEditor({ path }: { path: string }) {
  const { subPath, typeId, revision } = useDownloadUrl(path);
  const fsRef = useMemo(() => (typeId ? new FSRef(subPath, typeId) : null), [subPath, typeId]);
  if (!fsRef) {
    return (
      <div className="p-6 text-sm">
        <Trans>Could not open this document: {path}</Trans>
      </div>
    );
  }
  return <DocxAssetEditor key={path} fsRef={fsRef} reloadKey={revision} />;
}

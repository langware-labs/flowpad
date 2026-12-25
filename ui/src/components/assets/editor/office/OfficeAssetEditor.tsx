import {
  useCallback,
  useRef,
  useState,
  type ComponentType,
  type ForwardRefExoticComponent,
  type ReactNode,
  type RefAttributes,
} from 'react';
import { MessageSquare } from 'lucide-react';
import { Trans } from '@lingui/react/macro';
import type { FSRef } from '@sdk';
import { basename, dirname } from '@src/components/asset-manager/asset-row-helpers';
import { Badge } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { AssetEditorHeader } from '../AssetEditorHeader';
import { FileConflictNotice } from '../file-conflict';
import { useAssetReadOnly } from '../read-only';
import type { OfficeThread } from './CommentsPanel';
import type { OfficeKind } from './OfficeFrame';
import type { OfficeFileEditorHandle, OfficeFileEditorProps } from './use-office-document';

export interface OfficeAssetEditorProps {
  fsRef: FSRef;
  /** Moves when the file changed on disk. */
  reloadKey: string | number | undefined;
  onUserEdit?: () => void;
}

/** A word in the header about the document, such as what this editor cannot show of it. */
export function OfficeNotice({ title, testId, children }: { title?: string; testId?: string; children: ReactNode }) {
  return (
    <Badge variant="secondary" className="px-1.5 text-[11px] font-medium" title={title} data-testid={testId}>
      {children}
    </Badge>
  );
}

/** An Office editor with its header: comments, Save, and what it cannot show. */
export function OfficeAssetEditor<Review extends { threads: readonly OfficeThread[] }>({
  fsRef,
  reloadKey,
  onUserEdit,
  kind,
  FileEditor,
  Notice,
}: OfficeAssetEditorProps & {
  kind: OfficeKind;
  FileEditor: ForwardRefExoticComponent<OfficeFileEditorProps<Review> & RefAttributes<OfficeFileEditorHandle>>;
  Notice: ComponentType<{ review: Review }>;
}) {
  const path = fsRef.path;
  const readOnly = useAssetReadOnly();
  const editorRef = useRef<OfficeFileEditorHandle | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [review, setReview] = useState<Review | null>(null);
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
            {review && <Notice review={review} />}
            {saveError && (
              <span
                className="max-w-64 truncate rounded border border-destructive bg-destructive/10 px-1.5 text-xs"
                title={saveError}
                data-testid={`${kind}-save-error`}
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
              data-testid={`${kind}-comments-toggle`}
            >
              <MessageSquare className="h-3.5 w-3.5" />
              <Trans>Comments</Trans>
              {count > 0 && <span className="text-muted-foreground">{count}</span>}
            </Button>
            {readOnly ? (
              <OfficeNotice>
                <Trans>Read-only</Trans>
              </OfficeNotice>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                className="h-6 flex-shrink-0 px-2"
                onClick={() => void editorRef.current?.save()}
                disabled={!dirty}
                data-testid={`${kind}-save`}
              >
                <Trans>Save</Trans>
              </Button>
            )}
          </>
        }
      />
      {conflict && (
        <FileConflictNotice
          onDiscard={() => editorRef.current?.discard()}
          onOverwrite={() => void editorRef.current?.save(true)}
        />
      )}
      <div className="min-h-0 flex-1">
        <FileEditor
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
          onConflict={setConflict}
        />
      </div>
    </div>
  );
}

import { useLingui } from '@lingui/react/macro';
import { forwardRef, useCallback, useEffect, useState } from 'react';
import { useTheme } from 'next-themes';
import type { CommandResult } from '@pptx-editor.dev/core/editor';
import { CommentsPanel } from '../office/CommentsPanel';
import { OfficeFrame } from '../office/OfficeFrame';
import { useCommentAuthor } from '../office/use-comment-author';
import {
  useOfficeDocument,
  type OfficeFileEditorHandle,
  type OfficeFileEditorProps,
} from '../office/use-office-document';
import type { PptxCommentDraft, PptxReview, PptxThread } from './pptx-comments';
import type { PptxDocument } from './pptx-runtime';

type Runtime = typeof import('./pptx-runtime');

const PPTX_MIME = 'application/vnd.openxmlformats-officedocument.presentationml.presentation';
const load = () => import('./pptx-runtime');

/**
 * The .pptx editor: the deck as PowerPoint lays it out, editable, saved back into the file
 * (`use-office-document.ts`). A comment is part of the deck, so it is an edit like any other:
 * it can be undone, and reaches the file on Save (see `pptx-comments.ts`).
 */
export const PptxFileEditor = forwardRef<OfficeFileEditorHandle, OfficeFileEditorProps<PptxReview>>(
  function PptxFileEditor(props, ref) {
    const { readOnly, commentsOpen, onCommentsOpenChange, review } = props;
    const { t } = useLingui();
    const dark = useTheme().resolvedTheme === 'dark';
    const author = useCommentAuthor();

    const [activeId, setActiveId] = useState<string | null>(null);
    const [draft, setDraft] = useState<PptxCommentDraft | null>(null);
    const [commentError, setCommentError] = useState<string | null>(null);

    const file = useOfficeDocument<PptxDocument, Runtime, PptxReview>(props, ref, {
      mime: PPTX_MIME,
      unreadable: t`This is not a PowerPoint presentation this editor can read`,
      load,
      readReview: ({ editor }, { readReview }) => readReview(editor),
      onReviewError: setCommentError,
    });
    const { library, bytes, editorRef } = file;
    useEffect(() => setDraft(null), [bytes]);

    /** Runs a comment command; null means the slide it was for is gone. */
    const act = (command: (editor: PptxDocument['editor'], library: Runtime) => CommandResult | null): boolean => {
      if (!editorRef.current || !library) return false;
      const result = command(editorRef.current.editor, library);
      setCommentError(
        !result
          ? t`The slide you were commenting on is no longer in the presentation.`
          : result.ok
            ? null
            : library.refusalMessage(result),
      );
      void file.readReview();
      return !!result?.ok;
    };

    const onComment = useCallback(() => {
      if (!editorRef.current || !library) return;
      const started = library.startDraft(editorRef.current.editor);
      setDraft(started);
      setCommentError(started ? null : t`A comment cannot be placed here.`);
      onCommentsOpenChange(true);
    }, [editorRef, library, onCommentsOpenChange, t]);

    const placeOf = (slide: number) => t`Slide ${slide + 1}`;
    const select = (thread: PptxThread) => {
      setActiveId(thread.id);
      if (editorRef.current) library?.showThread(editorRef.current.editor, thread);
    };

    const Surface = library?.PptxSurface;
    return (
      <OfficeFrame kind="pptx" containerRef={file.containerRef} error={file.error} loading={!Surface || !bytes}>
        <div className="min-w-0 flex-1">
          {Surface && bytes && (
            <Surface
              bytes={bytes}
              readOnly={readOnly}
              dark={dark}
              onEditor={file.onEditor}
              onEdit={file.onEdit}
              onOpenFailure={file.onOpenFailure}
              onComment={onComment}
            />
          )}
        </div>
        {commentsOpen && bytes && (
          <CommentsPanel
            kind="pptx"
            threads={(review?.threads ?? []).map((thread) => ({ ...thread, place: placeOf(thread.slide) }))}
            activeId={activeId}
            readOnly={readOnly}
            error={commentError}
            draft={draft && { quote: draft.quote, place: placeOf(draft.slide) }}
            hint={t`No comments yet. Select text or a shape and press Comment, or comment on the whole slide.`}
            onSelect={select}
            onAdd={(text) => !!draft && act((editor, lib) => lib.addComment(editor, draft, text, author))}
            onCancelDraft={() => setDraft(null)}
            onReply={(thread, text) => act((editor, lib) => lib.replyToComment(editor, thread, text, author))}
            onResolve={(thread, resolved) => void act((editor, lib) => lib.resolveComment(editor, thread, resolved))}
            onDelete={(thread) => void act((editor, lib) => lib.deleteComment(editor, thread))}
          />
        )}
      </OfficeFrame>
    );
  },
);

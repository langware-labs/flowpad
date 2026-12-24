import { useLingui } from '@lingui/react/macro';
import { forwardRef, useCallback, useEffect, useMemo, useState } from 'react';
import { useTheme } from 'next-themes';
import { useLocale } from '@src/contexts/locale-context';
import { CommentsPanel } from '../office/CommentsPanel';
import { OfficeFrame } from '../office/OfficeFrame';
import { useCommentAuthor } from '../office/use-comment-author';
import {
  messageOf,
  takeDocument,
  useOfficeDocument,
  type OfficeFileEditorHandle,
  type OfficeFileEditorProps,
} from '../office/use-office-document';
import type { CommentAction, DocxReview, DocxThread, EditorParagraph, TextRange } from './docx-comments';
import { draftRange, moveDraft, startDraft, type CommentDraft } from './docx-draft';
import type { Editor } from './docx-runtime';

const DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const NO_RANGES: readonly TextRange[] = [];

/**
 * The .docx editor: the document as Word lays it out, editable, saved back into the file
 * (`use-office-document.ts`). A comment is part of the document, so it is an edit like any
 * other: it can be undone, and reaches the file on Save (see `docx-comments.ts`).
 */
export const DocxFileEditor = forwardRef<OfficeFileEditorHandle, OfficeFileEditorProps<DocxReview>>(
  function DocxFileEditor(props, ref) {
    const { readOnly, commentsOpen, onCommentsOpenChange, review } = props;
    const { t } = useLingui();
    const locale = useLocale();
    const dark = useTheme().resolvedTheme === 'dark';
    const author = useCommentAuthor();

    const [activeId, setActiveId] = useState<string | null>(null);
    const [draft, setDraft] = useState<CommentDraft | null>(null);
    const [busy, setBusy] = useState(false);
    const [commentError, setCommentError] = useState<string | null>(null);

    const load = useCallback(async () => {
      const module = await import('./docx-runtime');
      return { module, labels: await module.loadLabels(locale) };
    }, [locale]);
    const file = useOfficeDocument<Editor, Awaited<ReturnType<typeof load>>, DocxReview>(props, ref, {
      mime: DOCX_MIME,
      unreadable: t`This is not a Word document this editor can read`,
      load,
      readReview: async (editor, { module }, unedited) => {
        const taken = unedited ?? editor.save();
        const paragraphs = editor.getParagraphs();
        return module.readReview(await taken, paragraphs);
      },
      onReviewError: setCommentError,
    });
    const { library, bytes, editorRef, onEdit: onFileEdit } = file;
    useEffect(() => setDraft(null), [bytes]);

    const onEdit = useCallback(() => {
      setDraft((d) => d && editorRef.current && moveDraft(d, editorRef.current.getParagraphs()));
      onFileEdit();
    }, [editorRef, onFileEdit]);

    const act = useCallback(
      async (action: (paragraphs: readonly EditorParagraph[]) => CommentAction): Promise<boolean> => {
        const editor = editorRef.current;
        if (!editor || !library) return false;
        setBusy(true);
        setCommentError(null);
        try {
          const { bytes: taken, handle: expected } = takeDocument(editor);
          const paragraphs = editor.getParagraphs();
          const docx = await library.module.applyCommentAction(
            await taken,
            action(paragraphs),
            paragraphs,
          );
          const { replaceDocument: outcome } = editor.exec({ type: 'replaceDocument', docx, expected });
          if (outcome?.ok) return true;
          setCommentError(
            outcome?.code === 'staleDocument'
              ? t`The document changed while the comment was being saved. Try again.`
              : t`The comment could not be written into this document.`,
          );
        } catch (err) {
          setCommentError(messageOf(err));
        } finally {
          setBusy(false);
        }
        return false;
      },
      [editorRef, library, t],
    );

    const onComment = useCallback(() => {
      const editor = editorRef.current;
      const range = editor?.getSelectionRange();
      if (!editor || !range) return;
      const started = startDraft(editor.getParagraphs(), range.anchor, range.head);
      setDraft(started);
      setCommentError(started ? null : t`A comment cannot be placed here.`);
      onCommentsOpenChange(true);
    }, [editorRef, onCommentsOpenChange, t]);

    const addComment = (text: string) =>
      act((paragraphs) => {
        const range = draft && draftRange(draft, paragraphs);
        if (!range) throw new Error(t`The text you selected is no longer in the document. Select the text again.`);
        return { kind: 'add', ...range, text, author };
      });

    const threads = useMemo(() => review?.threads ?? [], [review]);

    const select = (thread: DocxThread) => {
      setActiveId(thread.id);
      const [range] = thread.ranges;
      if (range) editorRef.current?.selectMatch(range);
    };

    // Clicking commented text in the document opens its thread.
    const onDocumentClick = useCallback(() => {
      const head = editorRef.current?.getSelectionRange()?.head;
      if (!head) return;
      const hit = threads.find((thread) =>
        thread.ranges.some(
          (r) => r.blockId === head.blockId && head.offset >= r.start && head.offset <= r.start + r.length,
        ),
      );
      setActiveId(hit?.id ?? null);
      if (hit) onCommentsOpenChange(true);
    }, [editorRef, onCommentsOpenChange, threads]);

    const marks = useMemo(() => threads.filter((th) => !th.resolved).flatMap((th) => th.ranges), [threads]);
    const activeMarks = useMemo(
      () => (commentsOpen && threads.find((th) => th.id === activeId)?.ranges) || NO_RANGES,
      [threads, activeId, commentsOpen],
    );

    const Surface = library?.module.DocxSurface;
    return (
      <OfficeFrame kind="docx" containerRef={file.containerRef} error={file.error} loading={!Surface || !bytes}>
        <div className="min-w-0 flex-1" onClick={onDocumentClick}>
          {Surface && bytes && (
            <Surface
              bytes={bytes}
              readOnly={readOnly}
              dark={dark}
              locale={locale}
              labels={library.labels}
              marks={marks}
              activeMarks={activeMarks}
              onEditor={file.onEditor}
              onEdit={onEdit}
              onOpenFailure={file.onOpenFailure}
              onComment={onComment}
            />
          )}
        </div>
        {commentsOpen && bytes && (
          <CommentsPanel
            kind="docx"
            threads={threads}
            activeId={activeId}
            readOnly={readOnly}
            busy={busy}
            error={commentError}
            draft={draft && { quote: draft.text.slice(draft.start, draft.end) }}
            hint={t`No comments yet. Select text in the document to comment on it.`}
            onSelect={select}
            onAdd={addComment}
            onCancelDraft={() => setDraft(null)}
            onReply={(thread, text) => act(() => ({ kind: 'reply', threadId: thread.id, text, author }))}
            onResolve={(thread, resolved) => void act(() => ({ kind: 'resolve', threadId: thread.id, resolved }))}
            onDelete={(thread) => void act(() => ({ kind: 'delete', threadId: thread.id }))}
          />
        )}
      </OfficeFrame>
    );
  },
);

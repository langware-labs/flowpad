import { Trans, useLingui } from '@lingui/react/macro';
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTheme } from 'next-themes';
import type { FSRef } from '@sdk';
import { useFileWatch } from '@sdk/react/hooks';
import { useLocale } from '@src/contexts/locale-context';
import { useAuth } from '@src/hooks/useAuth';
import { errorMessage } from '@src/lib/error-message';
import { DocxCommentsPanel } from './DocxCommentsPanel';
import type { CommentAction, DocxReview, DocxThread, EditorParagraph, TextRange } from './docx-comments';
import { draftRange, moveDraft, startDraft, type CommentDraft } from './docx-draft';
import type { Editor } from './docx-runtime';

type Runtime = typeof import('./docx-runtime');

const DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
/** Quiet time after an edit before the comments are read again. */
const REVIEW_READ_MS = 400;
const NO_RANGES: readonly TextRange[] = [];

export interface DocxFileEditorHandle {
  /** Write the document back into the .docx file. Resolves once the file is stored. */
  save(): Promise<void>;
}

interface DocxFileEditorProps {
  fsRef: FSRef;
  /** Moves when the file changed on disk. */
  reloadKey: string | number | undefined;
  readOnly: boolean;
  commentsOpen: boolean;
  onCommentsOpenChange: (open: boolean) => void;
  onDirtyChange?: (dirty: boolean) => void;
  onUserEdit?: () => void;
  /** The comments as last read from the document; null until the first read. */
  review: DocxReview | null;
  onReview: (review: DocxReview) => void;
  onSaveError?: (message: string | null) => void;
}

/**
 * The document's bytes, with what it was at that moment. The library takes the document when
 * `save()` is called and writes it out in the background: an edit made meanwhile is not in the
 * bytes, so everything that has to agree with them is read here, before anything is awaited.
 */
function takeDocument(editor: Editor, bytes: Uint8Array | Promise<ArrayBuffer> = editor.save()) {
  const handle = editor.getDocumentHandle();
  const isCurrent = (now = editor.getDocumentHandle()) =>
    now.loadId === handle.loadId && now.revision === handle.revision;
  return { bytes, handle, paragraphs: editor.getParagraphs(), isCurrent };
}

/** Documents left with unsaved edits, by file. Opening the file again shows them, until they are saved. */
const unsaved = new Map<string, { bytes: Promise<ArrayBuffer>; handle: ReturnType<Editor['getDocumentHandle']> }>();

const messageOf = (err: unknown) => errorMessage(err, String(err));

function sameBytes(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

/**
 * The .docx editor: the document as Word lays it out, editable, saved back into the file.
 *
 * Works as the .xlsx editor does: saving is explicit (Save, Cmd/Ctrl-S); the file is re-read
 * when it changes on disk unless there are unsaved edits, and the echo of our own save changes
 * nothing on screen. A comment is part of the document, so it is an edit like any other: it can
 * be undone, and reaches the file on Save (see `docx-comments.ts`).
 */
export const DocxFileEditor = forwardRef<DocxFileEditorHandle, DocxFileEditorProps>(
  function DocxFileEditor(props, ref) {
    const { fsRef, reloadKey, readOnly, commentsOpen, review } = props;
    const { t } = useLingui();
    const locale = useLocale();
    const dark = useTheme().resolvedTheme === 'dark';
    const { currentUser } = useAuth();
    const author = currentUser?.name || currentUser?.email || t`Me`;

    const callbacks = useRef(props);
    callbacks.current = props;

    const [runtime, setRuntime] = useState<{
      module: Runtime;
      labels: Awaited<ReturnType<Runtime['loadLabels']>>;
    } | null>(null);
    const [bytes, setBytes] = useState<Uint8Array | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [activeId, setActiveId] = useState<string | null>(null);
    const [draft, setDraft] = useState<CommentDraft | null>(null);
    const [busy, setBusy] = useState(false);
    const [commentError, setCommentError] = useState<string | null>(null);

    const containerRef = useRef<HTMLDivElement | null>(null);
    const editorRef = useRef<Editor | null>(null);
    /** The file's bytes as we last read or wrote them. */
    const stored = useRef<Uint8Array | null>(null);
    const dirtyRef = useRef(false);
    const saving = useRef<Promise<void> | null>(null);
    const reviewTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

    const setDirty = useCallback((dirty: boolean) => {
      if (dirtyRef.current === dirty) return;
      dirtyRef.current = dirty;
      if (!dirty) unsaved.delete(callbacks.current.fsRef.vpath);
      callbacks.current.onDirtyChange?.(dirty);
    }, []);

    // A layout effect: it runs while the library's editor is still there to give the document.
    useLayoutEffect(
      () => () => {
        const editor = editorRef.current;
        if (!editor || !dirtyRef.current) return;
        unsaved.set(callbacks.current.fsRef.vpath, { bytes: editor.save(), handle: editor.getDocumentHandle() });
      },
      [],
    );

    useEffect(() => {
      let cancelled = false;
      void import('./docx-runtime')
        .then(async (module) => ({ module, labels: await module.loadLabels(locale) }))
        .then((loaded) => !cancelled && setRuntime(loaded))
        .catch((err: unknown) => !cancelled && setError(messageOf(err)));
      return () => {
        cancelled = true;
      };
    }, [locale]);

    const path = fsRef.path;
    // An agent, or Word itself, writes the file without telling the app: watch it on disk.
    const [diskChange, setDiskChange] = useState(0);
    useFileWatch(fsRef.watchId, path, () => setDiskChange((n) => n + 1));
    useEffect(() => {
      // Unsaved edits win over a change on disk; the next save writes over it.
      if (dirtyRef.current) return;
      let cancelled = false;
      const kept = unsaved.get(fsRef.vpath);
      (kept?.bytes ?? fsRef.readBlob().then((blob) => blob.arrayBuffer()))
        .then((buffer) => {
          const next = new Uint8Array(buffer);
          if (cancelled || dirtyRef.current || (stored.current && sameBytes(stored.current, next))) return;
          if (kept) setDirty(true);
          else stored.current = next;
          setError(null);
          setDraft(null);
          setBytes(next);
        })
        .catch((err: unknown) => {
          if (kept) unsaved.delete(fsRef.vpath); // it could not be exported: the file opens the next time
          if (!cancelled) setError(messageOf(err));
        });
      return () => {
        cancelled = true;
      };
      // path + the two change signals are stable (see useFSRefContent's path-keying rationale).
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [path, reloadKey, diskChange]);

    const readComments = useCallback(async () => {
      const editor = editorRef.current;
      if (!editor || !runtime) return;
      try {
        // Exporting is slow the first time: with nothing edited, the file's own bytes say the same.
        const taken = takeDocument(editor, (!dirtyRef.current && stored.current) || undefined);
        const next = await runtime.module.readReview(await taken.bytes, taken.paragraphs);
        // An edit in the meantime has scheduled a newer read.
        if (editorRef.current !== editor || !taken.isCurrent()) return;
        callbacks.current.onReview(next);
      } catch (err) {
        setCommentError(messageOf(err));
      }
    }, [runtime]);

    const onEditor = useCallback(
      (editor: Editor | null) => {
        editorRef.current = editor;
        if (editor) void readComments();
      },
      [readComments],
    );
    useEffect(() => () => clearTimeout(reviewTimer.current), []);

    const onEdit = useCallback(() => {
      setDirty(true);
      setDraft((d) => d && editorRef.current && moveDraft(d, editorRef.current.getParagraphs()));
      callbacks.current.onUserEdit?.();
      clearTimeout(reviewTimer.current);
      reviewTimer.current = setTimeout(() => void readComments(), REVIEW_READ_MS);
    }, [readComments, setDirty]);

    const onOpenFailure = useCallback(() => setError(t`This is not a Word document this editor can read`), [t]);

    const save = useCallback(async () => {
      // One write at a time; a second press waits for the first and saves what came after it.
      await saving.current;
      const editor = editorRef.current;
      if (!editor || callbacks.current.readOnly) return;
      const write = async () => {
        try {
          // The editor reports a keystroke a moment after it: export first, then ask whether anything changed.
          const taken = takeDocument(editor);
          const saved = new Uint8Array(await taken.bytes);
          if (!dirtyRef.current) return;
          await callbacks.current.fsRef.writeBlob(new Blob([saved], { type: DOCX_MIME }));
          stored.current = saved;
          callbacks.current.onSaveError?.(null);
          // Once left, the editor no longer knows its document: compare with what was kept.
          const kept = editorRef.current === editor ? undefined : unsaved.get(callbacks.current.fsRef.vpath);
          if (taken.isCurrent(kept?.handle)) setDirty(false);
        } catch (err) {
          callbacks.current.onSaveError?.(messageOf(err));
        }
      };
      saving.current = write();
      await saving.current;
      saving.current = null;
    }, [setDirty]);

    useImperativeHandle(ref, () => ({ save }), [save]);

    useEffect(() => {
      const onKeyDown = (e: KeyboardEvent) => {
        if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 's') return;
        // An editor in a background tab must not answer.
        if (!containerRef.current || containerRef.current.offsetParent === null) return;
        e.preventDefault();
        e.stopPropagation();
        void save();
      };
      window.addEventListener('keydown', onKeyDown, true);
      return () => window.removeEventListener('keydown', onKeyDown, true);
    }, [save]);

    // ---- comments

    const act = useCallback(
      async (action: (paragraphs: readonly EditorParagraph[]) => CommentAction): Promise<boolean> => {
        const editor = editorRef.current;
        if (!editor || !runtime) return false;
        setBusy(true);
        setCommentError(null);
        try {
          const { bytes, handle: expected, paragraphs } = takeDocument(editor);
          const docx = await runtime.module.applyCommentAction(await bytes, action(paragraphs), paragraphs);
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
      [runtime, t],
    );

    const onComment = useCallback(() => {
      const editor = editorRef.current;
      const range = editor?.getSelectionRange();
      if (!editor || !range) return;
      const started = startDraft(editor.getParagraphs(), range.anchor, range.head);
      setDraft(started);
      setCommentError(started ? null : t`A comment cannot be placed here.`);
      callbacks.current.onCommentsOpenChange(true);
    }, [t]);

    const addComment = (text: string) =>
      act((paragraphs) => {
        const range = draft && draftRange(draft, paragraphs);
        if (!range) throw new Error(t`The text you selected is no longer in the document. Select the text again.`);
        return { kind: 'add', ...range, text, author };
      });

    const threads = useMemo(() => review?.threads ?? [], [review]);

    const select = useCallback((thread: DocxThread) => {
      setActiveId(thread.id);
      const [range] = thread.ranges;
      if (range) editorRef.current?.selectMatch(range);
    }, []);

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
      if (hit) callbacks.current.onCommentsOpenChange(true);
    }, [threads]);

    const marks = useMemo(() => threads.filter((th) => !th.resolved).flatMap((th) => th.ranges), [threads]);
    const activeMarks = useMemo(
      () => (commentsOpen && threads.find((th) => th.id === activeId)?.ranges) || NO_RANGES,
      [threads, activeId, commentsOpen],
    );

    const Surface = runtime?.module.DocxSurface;
    return (
      <div ref={containerRef} className="relative flex h-full w-full" data-testid="docx-editor">
        <div className="min-w-0 flex-1" onClick={onDocumentClick}>
          {Surface && bytes && (
            <Surface
              bytes={bytes}
              readOnly={readOnly}
              dark={dark}
              locale={locale}
              labels={runtime.labels}
              marks={marks}
              activeMarks={activeMarks}
              onEditor={onEditor}
              onEdit={onEdit}
              onOpenFailure={onOpenFailure}
              onComment={onComment}
            />
          )}
        </div>
        {commentsOpen && bytes && (
          <DocxCommentsPanel
            threads={threads}
            activeId={activeId}
            readOnly={readOnly}
            busy={busy}
            error={commentError}
            draftQuote={draft && draft.text.slice(draft.start, draft.end)}
            onSelect={select}
            onAdd={addComment}
            onCancelDraft={() => setDraft(null)}
            onReply={(thread, text) => act(() => ({ kind: 'reply', threadId: thread.id, text, author }))}
            onResolve={(thread, resolved) => void act(() => ({ kind: 'resolve', threadId: thread.id, resolved }))}
            onDelete={(thread) => void act(() => ({ kind: 'delete', threadId: thread.id }))}
          />
        )}
        {error ? (
          <div className="absolute inset-0 flex items-center justify-center bg-background p-6">
            <div
              role="alert"
              className="rounded-md border border-destructive bg-destructive/10 px-4 py-3 text-sm"
              data-testid="docx-error"
            >
              <Trans>Could not open this document: {error}</Trans>
            </div>
          </div>
        ) : !Surface || !bytes ? (
          <div className="absolute inset-0 flex items-center justify-center bg-background text-sm text-muted-foreground">
            <Trans>Loading…</Trans>
          </div>
        ) : null}
      </div>
    );
  },
);

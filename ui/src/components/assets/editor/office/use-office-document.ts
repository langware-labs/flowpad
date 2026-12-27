import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ForwardedRef,
} from 'react';
import type { FSRef } from '@sdk';
import { useFileWatch } from '@sdk/react/hooks';
import { errorMessage } from '@src/lib/error-message';
import { changedOnDisk, readBytes, sameBytes } from '../file-conflict';

/** Quiet time after an edit before the comments are read again. */
const REVIEW_READ_MS = 400;

/** What the Word and PowerPoint libraries have in common. */
export interface OfficeEditor {
  /** Takes the document as it is now, and writes it out. */
  save(): Promise<ArrayBuffer | Uint8Array>;
  /** The state of the document: every file opened has its own `loadId`, every edit moves `revision`. */
  getDocumentHandle(): { readonly loadId: string; readonly revision: number };
}

export interface OfficeFileEditorHandle {
  /** Write the document back into the file; `overwrite`: also over a change someone else made. */
  save(overwrite?: boolean): Promise<void>;
  /** Drop the edits and show the file as it is now. */
  discard(): void;
}

export interface OfficeFileEditorProps<Review> {
  fsRef: FSRef;
  /** Moves when the file changed on disk. */
  reloadKey: string | number | undefined;
  readOnly: boolean;
  commentsOpen: boolean;
  onCommentsOpenChange: (open: boolean) => void;
  onDirtyChange?: (dirty: boolean) => void;
  onUserEdit?: () => void;
  /** The comments as last read from the document; null until the first read. */
  review: Review | null;
  onReview: (review: Review) => void;
  onSaveError?: (message: string | null) => void;
  /** True when a save was held back because someone else changed the file; false once that is settled. */
  onConflict?: (conflict: boolean) => void;
}

type DocumentHandle = ReturnType<OfficeEditor['getDocumentHandle']>;

const sameDocument = (a: DocumentHandle, b: DocumentHandle) => a.loadId === b.loadId && a.revision === b.revision;

/**
 * The document's bytes, with what it was at that moment. The library takes the document when
 * `save()` is called and may write it out in the background: an edit made meanwhile is not in the
 * bytes, so everything that has to agree with them is read here, before anything is awaited.
 */
export const takeDocument = (editor: OfficeEditor) => ({ bytes: editor.save(), handle: editor.getDocumentHandle() });

/**
 * Documents left with unsaved edits, by file, with the file they were made on. Opening the file
 * again shows them, until they are saved.
 */
const unsaved = new Map<string, ReturnType<typeof takeDocument> & { stored: Uint8Array | null }>();

export const messageOf = (err: unknown) => errorMessage(err, String(err));

const asBytes = (data: ArrayBuffer | Uint8Array) => (data instanceof Uint8Array ? data : new Uint8Array(data));

/**
 * The file behind an Office editor (Word, PowerPoint): read, watched on disk, written back.
 *
 * Works as the .xlsx editor does: saving is explicit (Save, Cmd/Ctrl-S); the file is re-read
 * when it changes on disk unless there are unsaved edits, and the echo of our own save changes
 * nothing on screen. Edits left unsaved are there when the file is opened again. A save never writes
 * over a change someone else made meanwhile: it reports a conflict, and the person decides.
 */
export function useOfficeDocument<E extends OfficeEditor, Library, Review>(
  props: OfficeFileEditorProps<Review>,
  ref: ForwardedRef<OfficeFileEditorHandle>,
  options: {
    mime: string;
    /** Shown for a file the library cannot open. */
    unreadable: string;
    /** Loads the library. A new function loads again. */
    load: () => Promise<Library>;
    /**
     * Reads the comments; runs when a document opens and after edits. `unedited` is the file itself
     * while nothing is edited: it says the same as an export, without its cost.
     */
    readReview: (editor: E, library: Library, unedited: Uint8Array | undefined) => Review | Promise<Review>;
    onReviewError: (message: string) => void;
  },
) {
  const { fsRef, reloadKey } = props;
  const { load, unreadable } = options;
  const latest = useRef({ props, options });
  latest.current = { props, options };

  const [library, setLibrary] = useState<Library | null>(null);
  const [bytes, setBytes] = useState<Uint8Array | null>(null);
  const [error, setError] = useState<string | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<E | null>(null);
  /** The file's bytes as we last read or wrote them. */
  const stored = useRef<Uint8Array | null>(null);
  const dirtyRef = useRef(false);
  const saving = useRef<Promise<void> | null>(null);
  const reviewTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const setDirty = useCallback((dirty: boolean) => {
    if (dirtyRef.current === dirty) return;
    dirtyRef.current = dirty;
    const { fsRef: file, onDirtyChange, onConflict } = latest.current.props;
    if (!dirty) {
      unsaved.delete(file.vpath);
      onConflict?.(false);
    }
    onDirtyChange?.(dirty);
  }, []);

  // A layout effect: it runs while the library's editor is still there to give the document.
  useLayoutEffect(
    () => () => {
      const editor = editorRef.current;
      if (!editor || !dirtyRef.current) return;
      unsaved.set(latest.current.props.fsRef.vpath, { ...takeDocument(editor), stored: stored.current });
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    load()
      .then((loaded) => !cancelled && setLibrary(loaded))
      .catch((err: unknown) => !cancelled && setError(messageOf(err)));
    return () => {
      cancelled = true;
    };
  }, [load]);

  const path = fsRef.path;
  // An agent, or Office itself, writes the file without telling the app: watch it on disk.
  const [diskChange, setDiskChange] = useState(0);
  useFileWatch(fsRef.watchId, path, () => setDiskChange((n) => n + 1));
  useEffect(() => {
    // Unsaved edits stay on screen over a change on disk; the next save asks which one to keep.
    if (dirtyRef.current) return;
    let cancelled = false;
    const kept = unsaved.get(fsRef.vpath);
    (kept?.bytes ?? readBytes(fsRef))
      .then((data) => {
        const next = asBytes(data);
        if (cancelled || dirtyRef.current || (stored.current && sameBytes(stored.current, next))) return;
        stored.current = kept ? kept.stored : next;
        if (kept) setDirty(true);
        setError(null);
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

  const readReview = useCallback(async () => {
    clearTimeout(reviewTimer.current);
    const editor = editorRef.current;
    if (!editor || !library) return;
    const { options: read, props: to } = latest.current;
    try {
      const reading = read.readReview(editor, library, (!dirtyRef.current && stored.current) || undefined);
      const handle = editor.getDocumentHandle();
      const review = await reading;
      // An edit in the meantime has scheduled a newer read.
      if (editorRef.current === editor && sameDocument(handle, editor.getDocumentHandle())) to.onReview(review);
    } catch (err) {
      read.onReviewError(messageOf(err));
    }
  }, [library]);

  /** The library's editor once its document is open; null when it goes away. */
  const onEditor = useCallback(
    (editor: E | null) => {
      editorRef.current = editor;
      if (editor) void readReview();
    },
    [readReview],
  );
  useEffect(() => () => clearTimeout(reviewTimer.current), []);

  /** A person changed the document. */
  const onEdit = useCallback(() => {
    setDirty(true);
    latest.current.props.onUserEdit?.();
    clearTimeout(reviewTimer.current);
    reviewTimer.current = setTimeout(() => void readReview(), REVIEW_READ_MS);
  }, [readReview, setDirty]);

  const discard = useCallback(() => {
    stored.current = null; // whatever the file holds now is shown, even what these edits were made on
    setDirty(false);
    setDiskChange((n) => n + 1);
  }, [setDirty]);

  const save = useCallback(
    async (overwrite = false) => {
      // One write at a time; a second press waits for the first and saves what came after it.
      await saving.current;
      const editor = editorRef.current;
      const { fsRef: file, readOnly, onSaveError, onConflict } = latest.current.props;
      if (!editor || readOnly) return;
      const write = async () => {
        try {
          // The editor reports a keystroke a moment after it: export first, then ask whether anything changed.
          const { bytes: exported, handle } = takeDocument(editor);
          const saved = asBytes(await exported);
          if (!dirtyRef.current) return;
          if (!overwrite && (await changedOnDisk(file, stored.current))) {
            onConflict?.(true);
            return;
          }
          await file.writeBlob(new Blob([saved as Uint8Array<ArrayBuffer>], { type: latest.current.options.mime }));
          stored.current = saved;
          onSaveError?.(null);
          onConflict?.(false);
          // Once left, the editor no longer knows its document: compare with what was kept.
          const kept = editorRef.current === editor ? undefined : unsaved.get(file.vpath);
          if (kept) kept.stored = saved;
          if (sameDocument(handle, kept?.handle ?? editor.getDocumentHandle())) setDirty(false);
        } catch (err) {
          onSaveError?.(messageOf(err));
        }
      };
      saving.current = write();
      await saving.current;
      saving.current = null;
    },
    [setDirty],
  );

  useImperativeHandle(ref, () => ({ save, discard }), [save, discard]);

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

  const onOpenFailure = useCallback(() => setError(unreadable), [unreadable]);

  return { library, bytes, error, containerRef, editorRef, onEditor, onEdit, onOpenFailure, readReview };
}

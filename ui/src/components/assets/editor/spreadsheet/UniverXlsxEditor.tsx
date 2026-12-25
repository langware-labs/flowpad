import { Trans } from '@lingui/react/macro';
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { useTheme } from 'next-themes';
import type { IWorkbookData } from '@univerjs/presets';
import type { FSRef } from '@sdk';
import { errorMessage } from '@src/lib/error-message';
import { changedOnDisk, readBytes, sameBytes } from '../file-conflict';
import type { MountedWorkbook } from './univer-runtime';

const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export interface UniverXlsxEditorHandle {
  /** Write the edits back into the .xlsx file; `overwrite`: also over a change someone else made. */
  save(overwrite?: boolean): Promise<void>;
  /** Drop the edits and show the file as it is now. */
  discard(): void;
}

interface UniverXlsxEditorProps {
  /** FSRef to the .xlsx file (binary). */
  fsRef: FSRef;
  /** Entity `updated_date`-derived token — re-reads on out-of-band change. */
  reloadKey: string | number | undefined;
  onDirtyChange?: (dirty: boolean) => void;
  onUserEdit?: () => void;
  /** Non-null when the file holds something a save would lose: the editor is then read-only. */
  onReadOnlyReason?: (reason: string | null) => void;
  onSaveError?: (message: string | null) => void;
  /** True when a save was held back because someone else changed the file; false once that is settled. */
  onConflict?: (conflict: boolean) => void;
}

interface Session {
  mounted: MountedWorkbook;
  readOnly: boolean;
  /** The file as we last read or wrote it, and the snapshot it holds. A save writes the difference from these. */
  stored: Uint8Array<ArrayBuffer>;
  saved: IWorkbookData;
}

/** Workbooks left with unsaved edits, by file. Opening the file again shows them, until they are saved. */
const unsaved = new Map<string, Pick<Session, 'stored' | 'saved'> & { current: IWorkbookData }>();

/**
 * The .xlsx editor: the file as Excel shows it — fills, fonts, borders, widths, merges,
 * number formats, live formulas — editable, and saved back INTO the original file (only
 * what changed is written; see `xlsx-model.ts`).
 *
 * Saving is explicit (the header's Save button, Cmd/Ctrl-S): a binary file is rewritten
 * whole, so it is not done on every keystroke. A file with a part a save would lose opens
 * read-only and reports why through `onReadOnlyReason`.
 *
 * Re-reads when `reloadKey` moves (an agent rewrote the file), unless there are unsaved
 * edits — those are kept, as `useFSRefContent`'s dirty guard does for text files. A
 * re-read that finds the bytes it already shows keeps the grid as it is, so the echo of
 * our own save does not reset the selection and scroll position.
 */
export const UniverXlsxEditor = forwardRef<UniverXlsxEditorHandle, UniverXlsxEditorProps>(function UniverXlsxEditor(
  { fsRef, reloadKey, onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError, onConflict },
  ref,
) {
  const { resolvedTheme } = useTheme();
  const dark = resolvedTheme === 'dark';

  const containerRef = useRef<HTMLDivElement | null>(null);
  const sessionRef = useRef<Session | null>(null);
  const dirtyRef = useRef(false);
  const saving = useRef(Promise.resolve());

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [discarded, setDiscarded] = useState(0);

  // The latest props through a ref: opening and saving must not be redone because a parent re-rendered.
  const callbacks = useRef({ fsRef, dark, onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError, onConflict });
  callbacks.current = { fsRef, dark, onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError, onConflict };

  const setDirty = useCallback((dirty: boolean) => {
    if (dirtyRef.current === dirty) return;
    dirtyRef.current = dirty;
    if (!dirty) {
      unsaved.delete(callbacks.current.fsRef.vpath);
      callbacks.current.onConflict?.(false);
    }
    callbacks.current.onDirtyChange?.(dirty);
  }, []);

  const path = fsRef.path;

  useEffect(() => {
    // Unsaved edits stay on screen over an out-of-band change; the next save asks which one to keep.
    if (dirtyRef.current) return;
    let cancelled = false;
    const load = async () => {
      try {
        const kept = unsaved.get(fsRef.vpath);
        const bytes = kept?.stored ?? (await readBytes(fsRef));
        if (cancelled) return;
        if (sessionRef.current && sameBytes(sessionRef.current.stored, bytes)) return;
        setLoading(true);
        setError(null);
        const runtime = await import('./univer-runtime');
        const { snapshot, readOnlyReason } = kept
          ? { snapshot: kept.current, readOnlyReason: null } // only an editable workbook has edits to keep
          : await runtime.workbookToUniver(bytes.buffer);
        const container = containerRef.current;
        if (cancelled || dirtyRef.current || !container) return;
        sessionRef.current?.mounted.dispose();
        const readOnly = readOnlyReason !== null;
        const mounted = runtime.mountWorkbook({
          container,
          data: snapshot,
          darkMode: callbacks.current.dark,
          readOnly,
          onEdit: () => {
            setDirty(true);
            callbacks.current.onUserEdit?.();
          },
        });
        sessionRef.current = { mounted, readOnly, stored: bytes, saved: kept?.saved ?? mounted.snapshot() };
        if (kept) setDirty(true);
        callbacks.current.onReadOnlyReason?.(readOnlyReason);
      } catch (err) {
        if (!cancelled) setError(errorMessage(err, String(err)));
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
    // the blob is read through the same fsRef as path; keying on path + reloadKey
    // is the stable signal (see useFSRefContent's path-keying rationale).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, reloadKey, discarded]);

  useEffect(
    () => () => {
      // The grid is a React root of its own, which cannot be closed while this one is rendering.
      // A reload closes it at once instead: the next grid goes into the same container.
      if (!sessionRef.current) return;
      const { mounted, stored, saved } = sessionRef.current;
      if (dirtyRef.current) unsaved.set(callbacks.current.fsRef.vpath, { stored, saved, current: mounted.snapshot() });
      queueMicrotask(() => mounted.dispose());
      sessionRef.current = null;
    },
    [],
  );

  useEffect(() => {
    sessionRef.current?.mounted.setDarkMode(dark);
  }, [dark]);

  const discard = useCallback(() => {
    sessionRef.current?.mounted.dispose();
    sessionRef.current = null;
    setDirty(false);
    setDiscarded((n) => n + 1);
  }, [setDirty]);

  const write = useCallback(
    async (overwrite: boolean) => {
      const session = sessionRef.current;
      if (!session || session.readOnly) return;
      const { mounted, stored, saved } = session;
      try {
        const runtime = await import('./univer-runtime');
        const current = mounted.snapshot();
        if (!runtime.hasEdits(saved, current)) {
          setDirty(false);
          return;
        }
        const { fsRef, onConflict } = callbacks.current;
        const bytes = new Uint8Array(await runtime.univerToWorkbook(saved, current, stored.buffer));
        if (!overwrite && (await changedOnDisk(fsRef, stored))) {
          onConflict?.(true);
          return;
        }
        await fsRef.writeBlob(new Blob([bytes], { type: XLSX_MIME }));
        callbacks.current.onSaveError?.(null);
        onConflict?.(false);
        // An edit made while the file was being written is not in it. Once left, the edits are the kept ones.
        const kept = sessionRef.current === session ? undefined : unsaved.get(fsRef.vpath);
        Object.assign(kept ?? session, { stored: bytes, saved: current });
        const now = sessionRef.current === session ? mounted.snapshot() : kept?.current;
        setDirty(!!now && runtime.hasEdits(current, now));
      } catch (err) {
        callbacks.current.onSaveError?.(errorMessage(err, String(err)));
      }
    },
    [setDirty],
  );

  /** One write at a time: a save asked for during another one writes what came after it. */
  const save = useCallback(
    (overwrite = false) => (saving.current = saving.current.then(() => write(overwrite))),
    [write],
  );

  useImperativeHandle(ref, () => ({ save, discard }), [save, discard]);

  // Cmd/Ctrl-S. Listened for on the window: while a cell is being edited the focus sits in
  // Univer's own editor, which it renders outside this component's subtree. The visibility
  // check keeps an editor in a background tab from answering.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== 's') return;
      if (!containerRef.current || containerRef.current.offsetParent === null) return;
      e.preventDefault();
      e.stopPropagation();
      void save();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [save]);

  return (
    <div className="relative h-full w-full" data-testid="xlsx-grid">
      <div ref={containerRef} className="h-full w-full" />
      {error ? (
        <div className="absolute inset-0 flex items-center justify-center bg-background text-sm text-destructive">
          <Trans>Failed to load workbook: {error}</Trans>
        </div>
      ) : loading ? (
        <div className="absolute inset-0 flex items-center justify-center bg-background text-sm text-muted-foreground">
          <Trans>Loading…</Trans>
        </div>
      ) : null}
    </div>
  );
});

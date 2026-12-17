import { Trans } from '@lingui/react/macro';
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { useTheme } from 'next-themes';
import type { IWorkbookData } from '@univerjs/presets';
import type { FSRef } from '@sdk';
import type { MountedWorkbook } from './univer-runtime';

const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export interface UniverXlsxEditorHandle {
  /** Write the edits back into the .xlsx file. Resolves once the file is stored. */
  save(): Promise<void>;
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
}

function sameBytes(a: ArrayBuffer, b: ArrayBuffer): boolean {
  if (a.byteLength !== b.byteLength) return false;
  const x = new Uint8Array(a);
  const y = new Uint8Array(b);
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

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
  { fsRef, reloadKey, onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError },
  ref,
) {
  const { resolvedTheme } = useTheme();
  const dark = resolvedTheme === 'dark';
  const darkRef = useRef(dark);
  darkRef.current = dark;

  const containerRef = useRef<HTMLDivElement | null>(null);
  const mountedRef = useRef<MountedWorkbook | null>(null);
  // What the grid was opened from: the file's bytes, and Univer's snapshot of them.
  const originalRef = useRef<ArrayBuffer | null>(null);
  const baseRef = useRef<IWorkbookData | null>(null);
  const dirtyRef = useRef(false);
  const readOnlyRef = useRef(false);

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Parent callbacks through refs: the load effect must not re-run because a parent re-rendered.
  const callbacks = useRef({ onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError });
  callbacks.current = { onDirtyChange, onUserEdit, onReadOnlyReason, onSaveError };

  const setDirty = useCallback((dirty: boolean) => {
    if (dirtyRef.current === dirty) return;
    dirtyRef.current = dirty;
    callbacks.current.onDirtyChange?.(dirty);
  }, []);

  const open = useCallback(
    async (bytes: ArrayBuffer, isCancelled: () => boolean) => {
      const runtime = await import('./univer-runtime');
      const { snapshot, readOnlyReason } = await runtime.workbookToUniver(bytes);
      const container = containerRef.current;
      if (isCancelled() || !container) return;
      mountedRef.current?.dispose();
      container.replaceChildren();
      readOnlyRef.current = readOnlyReason !== null;
      const mounted = runtime.mountWorkbook({
        container,
        data: snapshot,
        darkMode: darkRef.current,
        readOnly: readOnlyRef.current,
        onEdit: () => {
          setDirty(true);
          callbacks.current.onUserEdit?.();
        },
      });
      mountedRef.current = mounted;
      originalRef.current = bytes;
      baseRef.current = mounted.snapshot();
      setDirty(false);
      callbacks.current.onReadOnlyReason?.(readOnlyReason);
    },
    [setDirty],
  );

  const path = fsRef.path;

  useEffect(() => {
    // Unsaved edits win over an out-of-band change; the next save writes over it.
    if (dirtyRef.current) return;
    let cancelled = false;
    const load = async () => {
      try {
        const bytes = await (await fsRef.readBlob()).arrayBuffer();
        if (cancelled) return;
        if (mountedRef.current && originalRef.current && sameBytes(originalRef.current, bytes)) return;
        setLoading(true);
        setError(null);
        await open(bytes, () => cancelled);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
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
  }, [path, reloadKey]);

  useEffect(
    () => () => {
      mountedRef.current?.dispose();
      mountedRef.current = null;
    },
    [],
  );

  useEffect(() => {
    mountedRef.current?.setDarkMode(dark);
  }, [dark]);

  const save = useCallback(async () => {
    const mounted = mountedRef.current;
    const base = baseRef.current;
    const original = originalRef.current;
    if (!mounted || !base || !original || readOnlyRef.current) return;
    try {
      const runtime = await import('./univer-runtime');
      const current = mounted.snapshot();
      if (!runtime.hasEdits(base, current)) {
        setDirty(false);
        return;
      }
      const bytes = await runtime.univerToWorkbook(base, current, original);
      await fsRef.writeBlob(new Blob([bytes], { type: XLSX_MIME }));
      callbacks.current.onSaveError?.(null);
      if (JSON.stringify(base.sheetOrder) === JSON.stringify(current.sheetOrder)) {
        originalRef.current = bytes;
        baseRef.current = current;
        setDirty(false);
      } else {
        // A sheet was added or removed: the file numbers its sheets anew, so reopen from it.
        dirtyRef.current = false;
        await open(bytes, () => false);
      }
    } catch (err) {
      callbacks.current.onSaveError?.(err instanceof Error ? err.message : String(err));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, open, setDirty]);

  useImperativeHandle(ref, () => ({ save }), [save]);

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

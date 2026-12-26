import { DocumentDraft, type AssetDocument, type DocumentRef, type DocumentValue } from '@sdk/fs/AssetDocument';
import { useFileWatch } from '@sdk/react/hooks';
import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';

export interface MarkdownContentState {
  fields: Record<string, string>;
  typedFields: Record<string, DocumentValue>;
  hasFields: boolean;
  body: string;
  bodyStartLine: number;
  setField: (key: string, value: DocumentValue) => void;
  setBody: (body: string) => void;
  dropField: (key: string) => void;
  dirty: boolean;
  /** Live dirtiness, read now (not from the last render): true iff `save` would write something. */
  isDirty: () => boolean;
  saving: boolean;
  lastSync: Date | null;
  isLoading: boolean;
  loadError: Error | null;
  saveError: Error | null;
  conflict: boolean;
  metadataError: string | null;
  currentDocument: AssetDocument | null;
  inspectCurrent: () => Promise<void>;
  isMissing: boolean;
  recreate: () => Promise<void>;
  save: () => Promise<boolean>;
  /** Everything written so far is in the file once this resolves; `false`: it could not be saved. */
  flush: () => Promise<boolean>;
  reload: () => void;
}

function isConflict(error: unknown): boolean {
  const e = error as { response?: { status?: number }; status?: number; code?: string };
  return e?.response?.status === 409 || e?.status === 409 || e?.code === 'stale_document';
}

/** Send the draft's changes. The snapshot comes first: what is typed meanwhile stays unsaved in the draft. */
async function sendDraft(target: DocumentRef, draft: DocumentDraft): Promise<void> {
  const submitted = draft.snapshot();
  draft.accept(await target.updateDocument(draft.patch()), submitted);
}

/** Saves still on their way from an editor that already closed, by file: the next one to open the file waits for them. */
const leaving = new Map<string, Promise<unknown>>();

function saveOnLeave(target: DocumentRef, draft: DocumentDraft, after: Promise<unknown> | null): void {
  const saved = (async () => {
    await after;
    if (draft.dirty) await sendDraft(target, draft);
  })().catch((error: unknown) => console.error('[useMarkdownContent] The last edit was not saved:', error));
  leaving.set(target.path, saved);
  void saved.finally(() => { if (leaving.get(target.path) === saved) leaving.delete(target.path); });
}

/** Once the last edits of every document just closed are saved. A save also indexes, so search then knows them. */
export async function lastEditsSaved(): Promise<void> {
  while (leaving.size) await Promise.all(leaving.values());
}

async function readWhenSaved(target: DocumentRef): Promise<AssetDocument> {
  while (leaving.has(target.path)) await leaving.get(target.path);
  return target.readDocument();
}

/** A structured document draft; all YAML parsing and writing belongs to the backend. */
export function useMarkdownContent(
  fsRef: DocumentRef | null,
  options?: { autoSave?: boolean; autoSaveMs?: number; reloadKey?: string | number },
): MarkdownContentState {
  const [generation, redraw] = useReducer((n: number) => n + 1, 0);
  const [reloadTrigger, reload] = useReducer((n: number) => n + 1, 0);
  const [loadError, setLoadError] = useState<Error | null>(null);
  const [saveError, setSaveError] = useState<Error | null>(null);
  const [currentDocument, setCurrentDocument] = useState<AssetDocument | null>(null);
  const [conflict, setConflict] = useState(false);
  const [isMissing, setMissing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [lastSync, setLastSync] = useState<Date | null>(null);
  const draft = useRef<DocumentDraft | null>(null);
  const ref = useRef(fsRef);
  ref.current = fsRef;
  const saveBlocked = useRef(false);
  const inFlight = useRef(false);
  const pendingSave = useRef(false);
  const epoch = useRef(0);
  const identity = fsRef?.vpath ?? fsRef?.path ?? null;
  const previousLoad = useRef({ identity, reloadTrigger });
  const reloadKey = options?.reloadKey;
  // An out-of-band edit (an agent writing this doc) refreshes it now, not after
  // the next reindex. Watched only while on screen: a hidden tab is unmounted.
  const [diskTick, diskChanged] = useReducer((n: number) => n + 1, 0);
  useFileWatch(fsRef?.watchId, fsRef?.path, diskChanged);

  /** The save under way, and the document it belongs to. */
  const inFlightSave = useRef<Promise<unknown> | null>(null);
  const loadedFrom = useRef<DocumentRef | null>(null);
  const autoSave = options?.autoSave ?? true;
  const autoSaveOn = useRef(autoSave);
  autoSaveOn.current = autoSave;

  /** The document just left, until the next one is here: its editor closes after it, and hands over its last edit then. */
  const left = useRef<{ target: DocumentRef; draft: DocumentDraft } | null>(null);
  /** This document is being left (closed, or another takes its place): save now what the autosave timer had not. */
  const leave = useCallback(() => {
    const [target, current] = [loadedFrom.current, draft.current];
    if (!target || target.readOnly || !current || saveBlocked.current || !autoSaveOn.current) return;
    left.current = { target, draft: current };
    if (current.dirty) saveOnLeave(target, current, inFlightSave.current);
  }, []);

  useEffect(() => () => { leave(); ++epoch.current; }, [leave]);

  useEffect(() => {
    const previous = previousLoad.current;
    const explicit = identity !== previous.identity || reloadTrigger !== previous.reloadTrigger;
    previousLoad.current = { identity, reloadTrigger };
    if (!explicit && (draft.current?.dirty || inFlight.current || saveBlocked.current)) return;
    const token = ++epoch.current;
    const target = ref.current;
    // A reload token alone (the entity was re-saved — often by a backend push a
    // second after opening) is a refresh of the SAME document: keep the loaded
    // one on screen and swap the fresh copy in when it lands. Clearing it first
    // read as loading, and an editor that renders a spinner while loading
    // unmounted everything under it — an open dialog included.
    if (!explicit && draft.current && target) {
      void target.readDocument().then((document) => {
        if (epoch.current !== token || draft.current?.dirty || inFlight.current || saveBlocked.current) return;
        // Our own save echoing back (or a no-op touch): nothing to redraw.
        if (draft.current && draft.current.document.revision === document.revision) return;
        draft.current = new DocumentDraft(document);
        redraw();
      }).catch(() => { /* the loaded copy stays; the next reload or save surfaces a real failure */ });
      return;
    }
    // Another address, not a reload: "Discard edits and reload" means what it says.
    if (identity !== previous.identity) leave();
    // Nulling the ref renders nothing; redraw so a cleared draft reads as loading at once.
    if (draft.current) { draft.current = null; redraw(); }
    saveBlocked.current = false;
    inFlight.current = false;
    pendingSave.current = false;
    setSaving(false);
    setConflict(false);
    setCurrentDocument(null);
    setSaveError(null);
    setLoadError(null);
    setMissing(false);
    setLastSync(null);
    if (!target) return;
    void readWhenSaved(target).then((document) => {
      if (epoch.current !== token) return;
      draft.current = new DocumentDraft(document);
      loadedFrom.current = target;
      left.current = null;
      redraw();
    }).catch(async (error: unknown) => {
      if (epoch.current !== token) return;
      const missing = target.exists ? !(await target.exists().catch(() => true)) : false;
      if (epoch.current !== token) return;
      setMissing(missing);
      if (!missing) setLoadError(error instanceof Error ? error : new Error(String(error)));
    });
  }, [identity, reloadTrigger, reloadKey, diskTick, leave]);

  const saveRef = useRef<() => Promise<boolean>>(() => Promise.resolve(false));
  const save = useCallback(async () => {
    const target = ref.current;
    const current = draft.current;
    if (!target || target.readOnly || !current || saveBlocked.current) return false;
    if (!current.dirty) return true;
    if (inFlight.current) { pendingSave.current = true; return false; }
    const token = epoch.current;
    inFlight.current = true;
    setSaving(true);
    try {
      const request = sendDraft(target, current);
      inFlightSave.current = request.catch(() => {});
      await request;
      if (token !== epoch.current) return false;
      setLastSync(new Date());
      setSaveError(null);
      return true;
    } catch (error) {
      if (token !== epoch.current) return false;
      // Any failure pauses automatic saving; a stale revision must never be retried.
      saveBlocked.current = true;
      setConflict(isConflict(error));
      setSaveError(error instanceof Error ? error : new Error(String(error)));
      return false;
    } finally {
      if (token === epoch.current) {
        inFlight.current = false;
        setSaving(false);
        redraw();
        if (pendingSave.current) { pendingSave.current = false; void saveRef.current(); }
      }
    }
  }, []);
  saveRef.current = save;
  const flush = useCallback(async () => {
    while (inFlight.current) await inFlightSave.current;
    return save();
  }, [save]);

  const setBody = useCallback((body: string) => {
    if (!draft.current && left.current) {
      const { target, draft: closed } = left.current;
      closed.body = body;
      saveOnLeave(target, closed, leaving.get(target.path) ?? inFlightSave.current);
      return;
    }
    if (!draft.current || ref.current?.readOnly) return;
    draft.current.body = body;
    redraw();
  }, []);
  const setField = useCallback((key: string, value: DocumentValue) => {
    if (!draft.current || ref.current?.readOnly) return;
    draft.current.fields[key] = value;
    redraw();
  }, []);
  const dropField = useCallback((key: string) => {
    if (!draft.current || ref.current?.readOnly) return;
    delete draft.current.fields[key];
    redraw();
  }, []);
  const inspectCurrent = useCallback(async () => {
    const token = epoch.current;
    try {
      const document = await ref.current?.readDocument();
      if (epoch.current === token && document) setCurrentDocument(document);
    } catch (error) {
      if (epoch.current === token) setSaveError(error instanceof Error ? error : new Error(String(error)));
    }
  }, []);
  const recreate = useCallback(async () => {
    try { await ref.current?.create?.(); reload(); }
    catch (error) { setLoadError(error instanceof Error ? error : new Error(String(error))); }
  }, []);

  const isDirty = useCallback(() => draft.current?.dirty ?? false, []);
  const dirty = draft.current?.dirty ?? false;
  const autoSaveMs = options?.autoSaveMs ?? 3000;
  useEffect(() => {
    if (!autoSave || !dirty || saveBlocked.current) return;
    const timer = setTimeout(() => { void saveRef.current(); }, autoSaveMs);
    return () => clearTimeout(timer);
  }, [autoSave, autoSaveMs, dirty, generation]);
  const current = draft.current;
  // Derived, never state: a state flag lags the draft ref by a render, and that render
  // read as an empty loaded file — an editor showed it and autosaved it over the file.
  const isLoading = !!fsRef && !current && !loadError && !isMissing;
  usePrimaryContentPending(isLoading);

  // Text inputs only expose scalars; structured metadata survives in the typed draft.
  const fields = Object.fromEntries(Object.entries(current?.fields ?? {}).filter(([, value]) =>
    value === null || typeof value !== 'object',
  ).map(([key, value]) => [key, value === null ? '' : typeof value === 'string' ? value : JSON.stringify(value)]));
  return {
    fields, typedFields: current?.fields ?? {}, hasFields: Object.keys(current?.fields ?? {}).length > 0,
    body: current?.body ?? '', bodyStartLine: current?.document.body_start_line ?? 1,
    setBody, setField, dropField, dirty, isDirty, saving, lastSync, isLoading, loadError,
    saveError, conflict, currentDocument, inspectCurrent, metadataError: current?.document.metadata_error ?? null,
    isMissing, recreate, save, flush, reload,
  };
}

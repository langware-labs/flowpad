import { Annotation, ExpressionNode, QueryFilter, QueryRequest, TypeId, type AnnotationSubkind } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { DEFAULT_NOTE_COLOR, type NoteColorToken } from '@src/components/notes/note-palette';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { computeReorder } from '@sdk/tabs/tab-order';
import { useMemo } from 'react';

/**
 * Sticky notes are `Annotation` rows of subkind `note`, pointing at the entity
 * they sit on through `target_type` / `target_id`; `data.color` is a note
 * palette token, `data.name` the entity's name and `data.dock` the tab's
 * `DockPointer` JSON when the note was written — what "Open" goes back to, the
 * same lossless round-trip a "bookmark what's open" favorite uses.
 *
 * ONE live query serves every surface (tab badges, the tab popover, the
 * Bookmarks list): writes need no refetch, the subscription splices them in.
 * The hub has no `annotation` entity, so notes are off in hub mode — the same
 * rule bookmarks follow.
 */
/** A quick prompt is a note too, so both subkinds are notes. */
export const NOTE_SUBKINDS: readonly AnnotationSubkind[] = ['note', 'quick_prompt'];

/** Where a note sits: the entity, its name and the view it was written on. */
export interface NoteTarget {
  typeId: TypeId;
  name: string;
  dock?: string | null;
}

/** The notes among `annotations`, newest first — the first one colours the tab badge. */
export function notesOf(annotations: readonly Annotation[]): Annotation[] {
  return annotations
    .filter((a) => !!a.subkind && NOTE_SUBKINDS.includes(a.subkind))
    .sort((a, b) => noteTime(b).localeCompare(noteTime(a)));
}

function noteTime(a: Annotation): string {
  return a.iso_timestamp || String(a.created_date ?? '');
}

/** The note's first line, for list rows. */
export function noteTitle(note: Annotation): string {
  return (note.content ?? '').trim().split('\n')[0] ?? '';
}

/** The key a note is grouped under: its target's TypeId string. */
export function noteTargetKey(note: Annotation): string | null {
  return note.target_type && note.target_id ? new TypeId(note.target_type, note.target_id).toString() : null;
}

/** TypeId string → that entity's notes, newest first (input order is kept). */
export function notesByTarget(notes: readonly Annotation[]): Map<string, Annotation[]> {
  const out = new Map<string, Annotation[]>();
  for (const n of notes) {
    const key = noteTargetKey(n);
    if (!key) continue;
    const list = out.get(key);
    if (list) list.push(n);
    else out.set(key, [n]);
  }
  return out;
}

export function newNote(
  target: NoteTarget,
  content: string,
  color: NoteColorToken = DEFAULT_NOTE_COLOR,
  extra: { subkind?: AnnotationSubkind; data?: Record<string, unknown> } = {},
): Annotation {
  return new Annotation({
    subkind: extra.subkind ?? 'note',
    target_type: target.typeId.type,
    target_id: target.typeId.id,
    content,
    data: { color, name: target.name, ...(target.dock ? { dock: target.dock } : {}), ...extra.data },
    iso_timestamp: new Date().toISOString(),
  });
}

export async function addNote(target: NoteTarget, content: string, color: NoteColorToken): Promise<void> {
  await newNote(target, content, color).save([]);
}

/** A colour-only save (no text): the tab's colour mark, not a note. One per entity. */
export function isTabMark(note: Annotation): boolean {
  return !!(note.data as { tab_color?: boolean } | undefined)?.tab_color;
}

/** Colour the entity's tab: re-colours its existing mark, else writes one. */
export async function setTabMark(target: NoteTarget, color: NoteColorToken, existing?: Annotation): Promise<void> {
  if (existing) return saveNote(existing, { color });
  await newNote(target, '', color, { data: { tab_color: true } }).save([]);
}

/** An icon picked for a tab or a quick prompt: a lucide name, drawn in a note colour. */
export interface PickedIcon {
  icon: string;
  color: NoteColorToken | null;
}

/** The icon a mark sets, if any. Its colour is `icon_color`: the mark's `color` is the tab's own. */
export function tabMarkIcon(mark: Annotation | undefined): PickedIcon | null {
  const data = mark?.data as { icon?: unknown; icon_color?: unknown } | undefined;
  if (typeof data?.icon !== 'string' || !data.icon) return null;
  return { icon: data.icon, color: (data.icon_color as NoteColorToken | undefined) ?? null };
}

/** The tab colour a mark sets — `null` when the mark carries only an icon. */
export function tabMarkColor(mark: Annotation | undefined): NoteColorToken | null {
  return (mark?.data as { color?: NoteColorToken } | undefined)?.color ?? null;
}

/** Sets (or, with `null`, resets) the tab's icon. The mark is removed once it holds neither colour nor icon. */
export async function setTabIcon(target: NoteTarget, value: PickedIcon | null, existing?: Annotation): Promise<void> {
  if (existing) {
    if (!value && !tabMarkColor(existing)) return deleteNote(existing);
    existing.data = { ...existing.data, icon: value?.icon ?? null, icon_color: value?.color ?? null };
    return void (await existing.save([]));
  }
  if (!value) return;
  // An icon-only mark: no tab colour (`color: null` overrides the default newNote sets).
  const data = { tab_color: true, color: null, icon: value.icon, icon_color: value.color };
  await newNote(target, '', DEFAULT_NOTE_COLOR, { data }).save([]);
}

/** Clears the tab's colour; a mark that still holds an icon stays. */
export async function clearTabColor(mark: Annotation): Promise<void> {
  if (!tabMarkIcon(mark)) return deleteNote(mark);
  mark.data = { ...mark.data, color: null };
  await mark.save([]);
}

/** What a note is drawn as: the icon picked for it (`null`: the sticky note), and its colour. */
export function noteIcon(note: Annotation): { icon: string | null; color: NoteColorToken | null } {
  const data = note.data as Partial<PickedIcon> | undefined;
  return { icon: data?.icon ?? null, color: data?.color ?? null };
}

export async function saveNote(
  note: Annotation,
  patch: { content?: string; color?: NoteColorToken; data?: Record<string, unknown> },
): Promise<void> {
  if (patch.content !== undefined) note.content = patch.content;
  if (patch.color || patch.data)
    note.data = { ...note.data, ...patch.data, ...(patch.color ? { color: patch.color } : {}) };
  await note.save([]);
}

export async function deleteNote(note: Annotation): Promise<void> {
  await note.delete();
}

/** Every note, on any entity, newest first. The subkind is matched on the server, so other annotations
 *  (terminal comments, lock flags) never come down. */
export function useAllNotes(enabled = true): Annotation[] {
  return useNotesAndMarks(enabled).notes;
}

/** The same one query, split: the notes, and the tabs' colour marks (never listed as notes). */
export function useNotesAndMarks(enabled = true): { notes: Annotation[]; marks: Annotation[] } {
  const started = useAfterPrimaryContent();
  const request = useMemo(
    () =>
      new QueryRequest({
        type: Annotation.type,
        scope: [],
        query: new QueryFilter({ match: new ExpressionNode({ op: '$IN', operands: ['subkind', [...NOTE_SUBKINDS]] }) }),
        name: 'allNotes',
      }),
    [],
  );
  const { data = [] } = useEntitiesQuery<Annotation>(request, { enabled: enabled && started && !isHubOnly() });
  return useMemo(() => {
    const all = notesOf(data);
    return { notes: all.filter((n) => !isTabMark(n)), marks: all.filter(isTabMark) };
  }, [data]);
}

/**
 * Quick prompts are notes too — subkind `quick_prompt` counts as a note, so they keep every note
 * behaviour. Scope is the target: the user (`Mine`, every project) or the project. `data.order` is the
 * manual order (a drag stamps it); a prompt never dragged sorts after those, last used first.
 * `data.icon` is the icon picked in place of the sticky note, drawn in `data.color`.
 */
export interface QuickPromptOwners {
  userId?: string | null;
  projectId?: string | null;
}

export function quickPromptTime(note: Annotation): string {
  const used = (note.data as { last_used_at?: string } | undefined)?.last_used_at;
  return used || noteTime(note);
}

function quickPromptOrder(note: Annotation): number | null {
  const order = (note.data as { order?: unknown } | undefined)?.order;
  return typeof order === 'number' ? order : null;
}

/** Manual order first; the never-ordered ones after, last used first. */
export function sortQuickPrompts<T extends Annotation>(notes: readonly T[]): T[] {
  const placed = notes.filter((n) => quickPromptOrder(n) !== null);
  const rest = notes.filter((n) => quickPromptOrder(n) === null);
  return [
    ...placed.sort((a, b) => quickPromptOrder(a)! - quickPromptOrder(b)!),
    ...rest.sort((a, b) => quickPromptTime(b).localeCompare(quickPromptTime(a))),
  ];
}

/** Put `dragId` next to its anchor among `siblings` (one folder's prompts); only the rows that moved are saved. */
export async function reorderQuickPrompt(
  siblings: readonly Annotation[],
  dragId: string,
  anchor: { afterId?: string; beforeId?: string },
): Promise<void> {
  const byId = new Map(siblings.map((n) => [String(n.id), n]));
  const next = computeReorder([...byId.keys()], dragId, anchor.afterId ?? null, anchor.beforeId ?? null);
  await Promise.all(
    next.map((id, i) => {
      const note = byId.get(id)!;
      return quickPromptOrder(note) === i + 1 ? undefined : saveNote(note, { data: { order: i + 1 } });
    }),
  );
}

/** Which annotations are this user's and this project's quick prompts — the server-side twin of `quickPromptsFor`. */
export function quickPromptMatch(owners: QuickPromptOwners): ExpressionNode {
  const owner = (type: string, id: string) => new ExpressionNode({ target_type: type, target_id: id });
  const mine = [
    ...(owners.userId ? [owner('user', owners.userId)] : []),
    ...(owners.projectId ? [owner('project', owners.projectId)] : []),
  ];
  return new ExpressionNode({
    op: '$AND',
    operands: [new ExpressionNode({ subkind: 'quick_prompt' }), new ExpressionNode({ op: '$OR', operands: mine })],
  });
}

/** This user's and this project's quick prompts, in their order. */
export function quickPromptsFor(annotations: readonly Annotation[], owners: QuickPromptOwners): Annotation[] {
  const ownerOf: Record<string, string | null | undefined> = { user: owners.userId, project: owners.projectId };
  return sortQuickPrompts(
    annotations.filter((a) => {
      const id = a.target_type ? ownerOf[a.target_type] : null;
      return !!id && a.target_id === id && a.subkind === 'quick_prompt';
    }),
  );
}

/** Returns the new prompt at once — its id is known before the save lands, so the list can spot its row. */
export function addQuickPrompt(
  content: string,
  owner: { type: 'user' | 'project'; id: string; name: string },
  /** The prompts already listed: the new one goes above them all. */
  existing: readonly Annotation[] = [],
): Annotation {
  const target = { typeId: new TypeId(owner.type, owner.id), name: owner.name };
  const first = Math.min(1, ...existing.map((n) => quickPromptOrder(n) ?? 1)) - 1;
  const data = { last_used_at: new Date().toISOString(), order: first };
  const note = newNote(target, content, DEFAULT_NOTE_COLOR, { subkind: 'quick_prompt', data });
  void note.save([]);
  return note;
}

export async function touchQuickPrompt(note: Annotation): Promise<void> {
  await saveNote(note, { data: { last_used_at: new Date().toISOString() } });
}

/** Quick prompts are notes, so they ride the one notes query — no second subscription. */
export function useQuickPrompts(owners: QuickPromptOwners, enabled = true): Annotation[] {
  const notes = useAllNotes(enabled);
  return useMemo(() => quickPromptsFor(notes, owners), [notes, owners.userId, owners.projectId]);
}

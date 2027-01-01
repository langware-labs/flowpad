import { Annotation, TypeId } from '@sdk';
import { buildSharedAndPrivateContextSection } from '@src/components/conversation/prompt-building';

/** The note and the entity it sits on — the worker's whole context, in that order. */
export function noteWorkerContext(note: Annotation): TypeId[] {
  const out = [new TypeId(Annotation.type, note.id)];
  if (note.target_type && note.target_id) out.push(new TypeId(note.target_type, note.target_id));
  return out;
}

/**
 * The prompt a note's worker starts with. Built in the background and never
 * shown: the user sees only the toolbar. The note's text rides in full; the
 * context section lists the note and its entity so the worker can read both.
 */
export function buildNotePrompt(note: Annotation): string {
  const name = (note.data?.name as string | undefined) || `${note.target_type}/${note.target_id}`;
  const intro = `You are working on ${name} (${note.target_type}/${note.target_id}) and here is the note the user left on it:\n\n${(note.content ?? '').trim()}`;
  const ctx = buildSharedAndPrivateContextSection(noteWorkerContext(note), []);
  return ctx ? `${intro}\n\n${ctx}` : intro;
}

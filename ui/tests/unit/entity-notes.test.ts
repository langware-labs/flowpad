import { describe, expect, it, vi } from 'vitest';
import { AgenticProcess, Annotation, TypeId } from '@sdk';
import {
  newNote,
  notesByTarget,
  notesOf,
  noteTitle,
  quickPromptsFor,
  reorderQuickPrompt,
  sortQuickPrompts,
  clearTabColor,
  setTabIcon,
  tabMarkColor,
  tabMarkIcon,
} from '@src/hooks/use-entity-notes';
import { DEFAULT_NOTE_COLOR, NOTE_COLOR_TOKENS, NOTE_PALETTE, noteColor } from '@src/components/notes/note-palette';
import { buildNotePrompt, noteWorkerContext } from '@src/components/notes/useNoteWorker';

const PROC = new TypeId(AgenticProcess.type, 'd426b6f0-27d3-4d1d-a5b0-283fc0d160e7');
const OTHER = '7c0e7f8a-1b2c-4d3e-8f90-a1b2c3d4e5f6';
const target = { typeId: PROC, name: 'token-sources-tree-allocate', dock: '{"page":"dock"}' };

function note(content: string, iso: string, extra: Partial<Annotation> = {}): Annotation {
  const n = newNote(target, content, 'pink');
  n.iso_timestamp = iso;
  Object.assign(n, extra);
  return n;
}

describe('newNote', () => {
  it('is a note, the entity it sits on, its colour, name and view', () => {
    const n = newNote(target, 'Ask Dana', 'blue');
    expect(n.subkind).toBe('note');
    expect([n.target_type, n.target_id]).toEqual([PROC.type, PROC.id]);
    expect(n.data).toEqual({ color: 'blue', name: target.name, dock: target.dock });
    expect(n.content).toBe('Ask Dana');
  });
});

describe('notesOf', () => {
  it('keeps only notes, newest first — the first one colours the tab badge', () => {
    const old = note('old', '2026-10-20T10:00:00.000Z');
    const fresh = note('fresh', '2026-10-23T10:00:00.000Z');
    const comment = new Annotation({ subkind: 'comment', content: 'x', iso_timestamp: '2026-10-24T00:00:00.000Z' });
    expect(notesOf([old, comment, fresh]).map((n) => n.content)).toEqual(['fresh', 'old']);
  });
});

describe('notesByTarget', () => {
  it('groups notes by the entity they sit on, keeping order', () => {
    const a = note('a', '2026-10-23T10:00:00.000Z');
    const b = note('b', '2026-10-22T10:00:00.000Z');
    const other = note('c', '2026-10-21T10:00:00.000Z', { target_id: OTHER });
    const grouped = notesByTarget([a, b, other]);
    expect(grouped.get(PROC.toString())?.map((n) => n.content)).toEqual(['a', 'b']);
    expect(grouped.get(new TypeId(PROC.type, OTHER).toString())?.map((n) => n.content)).toEqual(['c']);
  });
});

describe('noteTitle', () => {
  it('is the first line', () => {
    expect(noteTitle(note('line one\nline two', ''))).toBe('line one');
  });
});

describe('note palette', () => {
  it('every colour has a face, a fold, a flap and ink', () => {
    for (const token of NOTE_COLOR_TOKENS) {
      const c = NOTE_PALETTE[token];
      expect(c.face).toHaveLength(2);
      expect([c.fold, c.flap, c.ink].every((v) => /^#[0-9A-Fa-f]{6}$/.test(v))).toBe(true);
    }
  });

  it('an unknown or missing colour is the default', () => {
    expect(noteColor('magenta').token).toBe(DEFAULT_NOTE_COLOR);
    expect(noteColor(undefined).token).toBe(DEFAULT_NOTE_COLOR);
  });
});

describe('note context worker', () => {
  it('works on the note and the entity it sits on, in that order', () => {
    const n = note('Ask Dana', '2026-10-23T10:00:00.000Z', { id: 'note-1' });
    expect(noteWorkerContext(n).map((t) => t.toString())).toEqual([
      new TypeId(Annotation.type, 'note-1').toString(),
      PROC.toString(),
    ]);
  });

  it("the prompt carries the entity and the note's full text", () => {
    const n = note('Ask Dana about the allocation rule\nbefore merging', '2026-10-23T10:00:00.000Z', { id: 'note-1' });
    const prompt = buildNotePrompt(n);
    expect(prompt).toContain(`You are working on ${target.name} (${PROC.type}/${PROC.id})`);
    expect(prompt).toContain('Ask Dana about the allocation rule\nbefore merging');
  });
});

describe('quickPromptsFor', () => {
  const USER = '56cb3eae-77ff-5727-8d01-08fce10852e0';
  const PROJECT = 'c82a1115-2f20-52e0-aa2a-4658898b5873';
  const qp = (content: string, type: string, id: string, used: string) =>
    new Annotation({
      subkind: 'quick_prompt',
      target_type: type,
      target_id: id,
      content,
      data: { color: 'yellow', last_used_at: used },
      iso_timestamp: '2026-11-01T00:00:00.000Z',
    });
  it("keeps this user's and this project's quick prompts, last used first", () => {
    const mine = qp('mine', 'user', USER, '2026-11-02T00:00:00.000Z');
    const proj = qp('project', 'project', PROJECT, '2026-11-05T00:00:00.000Z');
    const otherProject = qp('elsewhere', 'project', OTHER, '2026-11-06T00:00:00.000Z');
    const plainNote = note('just a note', '2026-11-06T00:00:00.000Z');
    const got = quickPromptsFor([mine, otherProject, plainNote, proj], { userId: USER, projectId: PROJECT });
    expect(got.map((n) => n.content)).toEqual(['project', 'mine']);
  });

  it('a dragged prompt keeps its place above the never-ordered ones, and a reorder saves only what moved', async () => {
    const mk = (content: string, order?: number) => {
      const n = qp(content, 'user', USER, '2026-11-02T00:00:00.000Z');
      Object.assign(n, { id: content, save: vi.fn(async () => n) });
      if (order !== undefined) n.data = { ...n.data, order };
      return n;
    };
    const [a, b, c] = [mk('a', 1), mk('b', 2), mk('c')];
    expect(sortQuickPrompts([c, b, a]).map((n) => n.content)).toEqual(['a', 'b', 'c']);
    await reorderQuickPrompt([a, b, c], 'c', { beforeId: 'b' });
    expect([a, b, c].map((n) => n.data?.order)).toEqual([1, 3, 2]);
    expect(a.save).not.toHaveBeenCalled();
  });
});

describe('tab icon on the tab mark', () => {
  function mark(data: Record<string, unknown>): Annotation {
    const m = newNote(target, '', 'pink', { data: { tab_color: true, ...data } });
    m.save = vi.fn(async () => m) as never;
    m.delete = vi.fn(async () => undefined) as never;
    return m;
  }

  it('sets the icon and its colour beside the tab colour, and Reset clears only the icon', async () => {
    const m = mark({});
    await setTabIcon(target, { icon: 'Rocket', icon_color: 'orange' }, m);
    expect(tabMarkIcon(m)).toEqual({ icon: 'Rocket', icon_color: 'orange' });
    expect(tabMarkColor(m)).toBe('pink');
    await setTabIcon(target, null, m);
    expect(tabMarkIcon(m)).toBeNull();
    expect(m.delete).not.toHaveBeenCalled();
  });

  it('an icon-only mark keeps its icon when the tab colour is cleared, and goes once both are gone', async () => {
    const m = mark({ color: null, icon: 'Rocket', icon_color: null });
    await clearTabColor(m);
    expect(m.delete).not.toHaveBeenCalled();
    await setTabIcon(target, null, m);
    expect(m.delete).toHaveBeenCalled();
  });
});

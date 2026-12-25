/** Comments on a .pptx, through the real library (no page), on a deck made here. */
import { createPptxEditor } from '@pptx-editor.dev/core/editor';
import { describe, expect, it } from 'vitest';
import {
  addComment,
  deleteComment,
  readReview,
  replyToComment,
  resolveComment,
  startDraft,
} from '@src/components/assets/editor/pptx/pptx-comments';
import { makePptx } from '../utils/pptx-fixture';

type Editor = ReturnType<typeof createPptxEditor>;

async function open(...slides: string[][]): Promise<Editor> {
  const editor = createPptxEditor({ substitutes: false });
  await editor.load(await makePptx(slides));
  return editor;
}

const DECK = [['Annual plan', 'The supplier delivers in ten days'], ['Budget']];

/** Selects these characters of the only paragraph of a text box, by its id's place on the slide. */
function selectText(editor: Editor, words: string) {
  const nodeId = editor.snapshot().shapes!.find(({ name }) => name === 'Text 3')!.nodeId;
  const start = DECK[0][1].indexOf(words);
  editor.setSelection({
    kind: 'text',
    nodeId,
    anchor: { paragraph: 0, offset: start + words.length }, // selected backwards, as a person may
    focus: { paragraph: 0, offset: start },
  });
  return nodeId;
}

const typeAt = (editor: Editor, nodeId: string, text: string) => {
  editor.setSelection({
    kind: 'text',
    nodeId,
    anchor: { paragraph: 0, offset: 0 },
    focus: { paragraph: 0, offset: 0 },
  });
  editor.input('text', text);
};

describe('pptx comments', () => {
  it('is on the selected words, and is in the file after a save', async () => {
    const editor = await open(...DECK);
    selectText(editor, 'ten days');
    const draft = startDraft(editor)!;
    expect(draft).toMatchObject({ slide: 0, quote: 'ten days' });
    expect(addComment(editor, draft, 'Make it seven? שלום', 'Noa')).toMatchObject({ ok: true });
    expect(Math.abs(Date.now() - Date.parse(readReview(editor).threads[0].date!))).toBeLessThan(60_000);
    const reopened = createPptxEditor({ substitutes: false });
    await reopened.load(editor.save()!);
    expect(readReview(reopened).threads).toMatchObject([
      { quote: 'ten days', text: 'Make it seven? שלום', author: 'Noa', slide: 0, resolved: false },
    ]);
  });

  it('written while the deck is edited: stays on its words, or on their shape when that text changed', async () => {
    const editor = await open(...DECK);
    const nodeId = selectText(editor, 'ten days');
    const draft = startDraft(editor)!;
    const other = editor.snapshot().shapes!.find(({ name }) => name === 'Text 2')!.nodeId;
    typeAt(editor, other, 'New ');
    editor.goToSlide(1);
    addComment(editor, draft, 'one', 'Noa');
    typeAt(editor, nodeId, 'Now ');
    editor.goToSlide(1);
    addComment(editor, draft, 'two', 'Noa');
    expect(readReview(editor).threads.map(({ text, quote, slide }) => [text, quote, slide])).toEqual([
      ['one', 'ten days', 0],
      ['two', 'Now The supplier delivers in ten days', 0],
    ]);
  });

  it('is on the slide when nothing is selected, and is refused when that slide is gone', async () => {
    const editor = await open(...DECK);
    editor.goToSlide(1);
    const draft = startDraft(editor)!;
    expect(draft).toMatchObject({ slide: 1, quote: '' });
    expect(addComment(editor, draft, 'Which year?', 'Noa')?.ok).toBe(true);
    expect(readReview(editor).threads).toMatchObject([
      { slide: 1, quote: null, thread: { anchor: { kind: 'slide' } } },
    ]);
    editor.exec({ type: 'deleteSlides', indices: [1] });
    expect(addComment(editor, draft, 'Late', 'Noa')).toBeNull();
  });

  it('reply, resolve, reopen and delete, also after another file was opened in the same editor', async () => {
    const editor = await open(...DECK);
    await editor.load(await makePptx(DECK));
    addComment(editor, startDraft(editor)!, 'Which one?', 'Noa');
    const thread = () => readReview(editor).threads[0];
    expect(replyToComment(editor, thread(), 'The first', 'Dan').ok).toBe(true);
    expect(thread().replies).toMatchObject([{ author: 'Dan', text: 'The first' }]);
    expect(resolveComment(editor, thread(), true).ok).toBe(true);
    expect(thread().resolved).toBe(true);
    expect(resolveComment(editor, thread(), false).ok).toBe(true);
    const seen = thread();
    expect(deleteComment(editor, { ...seen, thread: { ...seen.thread, author: 'Someone else' } }).ok).toBe(false);
    expect(deleteComment(editor, seen).ok).toBe(true);
    expect(readReview(editor).threads).toEqual([]);
  });
});

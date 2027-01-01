// @vitest-environment jsdom
/**
 * Comments in a .docx's own bytes: what is read, and what each action writes. The paragraph
 * list stands in for `editor.getParagraphs()`.
 */
import { describe, expect, it } from 'vitest';
import { applyCommentAction, readReview, type CommentAction } from '@src/components/assets/editor/docx/docx-comments';
import { makeDocx, readPart, REVIEWED_BODY } from '../utils/docx-fixture';

const listed = (...texts: string[]) => texts.map((text, i) => ({ blockId: `/word/document.xml#0.0.${i}`, text }));
const REVIEWED = listed(
  'The supplier delivers within ten days of the order.',
  'Payment is due monthlyweekly.',
  'Closing paragraph without comments.',
);
const reviewed = () => makeDocx(REVIEWED_BODY, { comments: true });
const add = (from: [number, number], to: [number, number], text = 'Why?'): CommentAction => ({
  kind: 'add',
  from: { blockId: `/word/document.xml#0.0.${from[0]}`, offset: from[1] },
  to: { blockId: `/word/document.xml#0.0.${to[0]}`, offset: to[1] },
  text,
  author: 'Noa Levi',
});
const plainText = (xml: string) => xml.replace(/<[^>]+>/g, '').trim();

describe('docx comments', () => {
  it('reads a thread with its reply, its place in the text, and the tracked changes', async () => {
    const review = await readReview(await reviewed(), REVIEWED);
    expect(review.hasTrackedChanges).toBe(true);
    expect(review.threads).toHaveLength(1);
    expect(review.threads[0]).toMatchObject({
      author: 'Dana',
      text: 'Can we make it seven?',
      resolved: false,
      quote: 'within ten days',
      ranges: [{ blockId: '/word/document.xml#0.0.0', start: 22, length: 15 }],
      replies: [{ author: 'Omer', text: 'Seven works.' }],
    });
  });

  it('adds the first comment to a file that has none, in the middle of a run, leaving the text alone', async () => {
    const paragraphs = listed('One two three');
    const before = await makeDocx('<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>One two three</w:t></w:r></w:p>');
    const after = await applyCommentAction(before, add([0, 4], [0, 7], 'First\nSecond line'), paragraphs);

    const [thread] = (await readReview(after, paragraphs)).threads;
    expect(thread).toMatchObject({ author: 'Noa Levi', text: 'First\nSecond line', quote: 'two' });
    const document = await readPart(after, 'word/document.xml');
    expect(plainText(document)).toBe('One two three');
    expect(document.match(/<w:b\/>/g)).toHaveLength(3); // each piece keeps the run's formatting
    expect(await readPart(after, '[Content_Types].xml')).toContain('/word/commentsExtended.xml');
    expect(await readPart(after, 'word/_rels/document.xml.rels')).toContain('comments.xml');
  });

  it('counts tabs, breaks and fields as the editor does', async () => {
    const paragraphs = listed('A\tB\n\ufffc end');
    const field = (type: string) => `<w:r><w:fldChar w:fldCharType="${type}"/></w:r>`;
    const file = await makeDocx(
      `<w:p><w:r><w:t>A</w:t><w:tab/><w:t>B</w:t><w:br/></w:r>${field('begin')}<w:r><w:instrText> PAGE </w:instrText></w:r>${field('separate')}<w:r><w:t>12</w:t></w:r>${field('end')}<w:r><w:t> end</w:t></w:r></w:p>`,
    );
    for (const [from, to, quote] of [
      [2, 3, 'B'],
      [6, 9, 'end'],
    ] as const) {
      const [thread] = (
        await readReview(await applyCommentAction(file, add([0, from], [0, to]), paragraphs), paragraphs)
      ).threads;
      expect(thread).toMatchObject({ quote, ranges: [{ start: from, length: to - from }] });
    }
  });

  it('spans paragraphs, also when the text was selected backwards', async () => {
    const after = await applyCommentAction(await reviewed(), add([2, 7], [0, 45]), REVIEWED);
    const thread = (await readReview(after, REVIEWED)).threads.find((t) => t.author === 'Noa Levi')!;
    expect(thread.ranges.map((r) => [r.start, r.length])).toEqual([
      [45, 6],
      [0, 29],
      [0, 7],
    ]);
  });

  it('replies, resolves and deletes a thread, touching nothing else', async () => {
    let file = await applyCommentAction(
      await reviewed(),
      { kind: 'reply', threadId: '0', text: 'Agreed', author: 'Noa' },
      REVIEWED,
    );
    file = await applyCommentAction(file, { kind: 'resolve', threadId: '0', resolved: true }, REVIEWED);
    const [thread] = (await readReview(file, REVIEWED)).threads;
    expect(thread.resolved).toBe(true);
    expect(thread.replies.map((r) => r.text)).toEqual(['Seven works.', 'Agreed']);

    file = await applyCommentAction(file, { kind: 'delete', threadId: '0' }, REVIEWED);
    expect((await readReview(file, REVIEWED)).threads).toEqual([]);
    const document = await readPart(file, 'word/document.xml');
    expect(document).not.toMatch(/comment(Range|Reference)/);
    expect(plainText(document)).toBe(plainText(await readPart(await reviewed(), 'word/document.xml')));
  });
});

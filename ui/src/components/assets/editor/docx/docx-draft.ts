import type { EditorParagraph, TextPoint } from './docx-comments';

/**
 * The text a new comment is being written on. The document stays editable meanwhile, so the
 * stretch is held as offsets into the whole document's text and moved with each edit: a
 * paragraph split before it changes both its paragraph and its offset.
 */
export interface CommentDraft {
  /** The document's text the offsets count in, one paragraph after another. */
  text: string;
  start: number;
  end: number;
}

type Paragraphs = readonly EditorParagraph[];

const textOf = (paragraphs: Paragraphs) => paragraphs.map((p) => p.text).join('\n');

function toOffset(paragraphs: Paragraphs, point: TextPoint): number | null {
  let start = 0;
  for (const { blockId, text } of paragraphs) {
    if (blockId === point.blockId) return start + point.offset;
    start += text.length + 1;
  }
  return null;
}

function toPoint(paragraphs: Paragraphs, offset: number): TextPoint {
  let index = 0;
  while (offset > paragraphs[index].text.length) offset -= paragraphs[index++].text.length + 1;
  return { blockId: paragraphs[index].blockId, offset };
}

/** A draft on the selected text, or null when that is not in a listed paragraph. */
export function startDraft(paragraphs: Paragraphs, anchor: TextPoint, head: TextPoint): CommentDraft | null {
  const [a, b] = [toOffset(paragraphs, anchor), toOffset(paragraphs, head)];
  if (a === null || b === null) return null;
  return { text: textOf(paragraphs), start: Math.min(a, b), end: Math.max(a, b) };
}

/**
 * The draft after an edit, taken as one stretch of the text replaced by another. New text is
 * part of the draft only when it is inside what is left of it.
 */
export function moveDraft(draft: CommentDraft, paragraphs: Paragraphs): CommentDraft {
  const { text: before, start, end } = draft;
  const text = textOf(paragraphs);
  if (text === before) return draft;
  const shorter = Math.min(before.length, text.length);
  let from = 0;
  while (from < shorter && before[from] === text[from]) from++;
  let tail = 0;
  while (tail < shorter - from && before[before.length - 1 - tail] === text[text.length - 1 - tail]) tail++;
  const to = before.length - tail;
  const moved = text.length - before.length;
  return {
    text,
    start: start < from ? start : Math.max(start, to) + moved,
    end: end <= from ? end : end < to ? from : end + moved,
  };
}

/** Where the draft is in the document now, or null when its text is gone. */
export function draftRange(draft: CommentDraft, paragraphs: Paragraphs): { from: TextPoint; to: TextPoint } | null {
  const { start, end } = moveDraft(draft, paragraphs);
  return start < end ? { from: toPoint(paragraphs, start), to: toPoint(paragraphs, end) } : null;
}

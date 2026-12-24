/**
 * The comments of a .pptx, through the free library's own public functions: it reads the threads
 * of a slide, and its comment commands write them as PowerPoint does. (Only the library's
 * ready-made panel is paid; without it the editor paints no marker on the slide.)
 */
import {
  readCommentThreads,
  shapeParagraphTexts,
  type CommandResult,
  type CommentTextRange,
  type CommentThread,
} from '@pptx-editor.dev/core/editor';
import { elements, presentationInfo, shapeTreeOf, type Element, type PptxPackage } from '@pptx-editor.dev/core/store';
import type { PptxEditorInstance } from '@pptx-editor.dev/react';
import type { OfficeThread } from '../office/CommentsPanel';

export interface PptxThread extends OfficeThread {
  /** The slide it is on, from 0. */
  slide: number;
  thread: CommentThread;
}

export interface PptxReview {
  threads: PptxThread[];
  /** Charts, which only the library's paid package draws. */
  hasCharts: boolean;
}

/** A comment being written: what was selected when it was started. */
export interface PptxCommentDraft {
  slideId: string;
  /** The slide as it was numbered then, from 0. */
  slide: number;
  nodeId?: string;
  range?: CommentTextRange;
  /** With `range`: the shape's text then. When it is another one now, `range` no longer names the same words. */
  text?: string;
  quote: string;
}

const CHART_PART = /^\/ppt\/charts\/chart\d*\.xml$/;

/** An element on the slide itself: comments cannot point into a group. */
const elementOf = (pkg: PptxPackage, part: string | undefined, nodeId: string | undefined): Element | undefined =>
  elements(shapeTreeOf(pkg, part)).find((e) => e.id === nodeId);

function quoteOf(element: Element | undefined, range?: CommentTextRange): string {
  if (!element) return '';
  const paragraphs = shapeParagraphTexts(element);
  if (!range) return paragraphs.join('\n').trim();
  return paragraphs
    .slice(range.start.paragraph, range.end.paragraph + 1)
    .map((text, i, { length }) =>
      text.slice(i === 0 ? range.start.offset : 0, i === length - 1 ? range.end.offset : undefined),
    )
    .join('\n');
}

/** The file stores UTC without saying so; the older format stores the writer's local time. */
const dateOf = ({ date }: { date?: string }, { format }: CommentThread): string | null =>
  date ? (format === 'legacy' || /(Z|[+-]\d\d:\d\d)$/.test(date) ? date : `${date}Z`) : null;

/** Whether the deck has the part that speaker notes hang on. */
export const hasNotesMaster = (editor: PptxEditorInstance): boolean =>
  !!editor.session && !!presentationInfo(editor.session.store.package).notesMasterPart;

export function readReview(editor: PptxEditorInstance): PptxReview {
  const pkg = editor.session?.store.package;
  if (!pkg) return { threads: [], hasCharts: false };
  const threads = presentationInfo(pkg).slides.flatMap(({ partName }, slide) =>
    readCommentThreads(pkg, partName).map((thread): PptxThread => {
      const { anchor } = thread;
      const element = 'nodeId' in anchor ? elementOf(pkg, partName, anchor.nodeId) : undefined;
      return {
        id: thread.id,
        author: thread.author,
        date: dateOf(thread, thread),
        text: thread.text,
        resolved: thread.resolved,
        cannotResolve: thread.format === 'legacy',
        replies: thread.replies.map((reply) => ({
          id: reply.id,
          author: reply.author,
          date: dateOf(reply, thread),
          text: reply.text,
        })),
        quote: anchor.kind === 'text' ? quoteOf(element, anchor) : quoteOf(element) || null,
        slide,
        thread,
      };
    }),
  );
  return { threads, hasCharts: [...pkg.parts.keys()].some((name) => CHART_PART.test(name)) };
}

/** A comment on the selected text, else on the selected shape, else on the slide shown. */
export function startDraft(editor: PptxEditorInstance): PptxCommentDraft | null {
  const { currentSlide: slide, selection, presentationView } = editor.snapshot();
  const pkg = editor.session?.store.package;
  if (!pkg || presentationView === 'slideMaster') return null;
  const at = presentationInfo(pkg).slides[slide];
  if (!at) return null;
  const onSlide = { slideId: at.sldId, slide, quote: '' };
  const nodeId =
    'nodeId' in selection
      ? selection.nodeId
      : selection.kind === 'shapes' && selection.nodeIds.length === 1
        ? selection.nodeIds[0]
        : undefined;
  const element = elementOf(pkg, at.partName, nodeId);
  if (!element) return onSlide;
  const text = quoteOf(element);
  if (selection.kind === 'text' && !selection.cell && !selection.diagramNode) {
    const [start, end] = [selection.anchor, selection.focus].sort(
      (a, b) => a.paragraph - b.paragraph || a.offset - b.offset,
    );
    const quote = quoteOf(element, { start, end });
    if (quote) return { ...onSlide, nodeId, range: { start, end }, text, quote };
  }
  return { ...onSlide, nodeId, quote: text };
}

/** The slide shown and editable, also when the sorter or the slide master was open. */
function goToSlide(editor: PptxEditorInstance, slide: number): void {
  if ((editor.snapshot().presentationView ?? 'normal') !== 'normal') {
    editor.exec({ type: 'setPresentationView', view: 'normal' });
  }
  editor.goToSlide(slide);
}

/** Writes the comment where it was started, or null when that slide is gone. */
export function addComment(
  editor: PptxEditorInstance,
  draft: PptxCommentDraft,
  text: string,
  author: string,
): CommandResult | null {
  const pkg = editor.session?.store.package;
  const slides = pkg ? presentationInfo(pkg).slides : [];
  const slide = slides.findIndex((s) => s.sldId === draft.slideId);
  if (!pkg || slide < 0) return null;
  const element = elementOf(pkg, slides[slide].partName, draft.nodeId);
  goToSlide(editor, slide);
  // Without a shape the command takes the selected one: this comment is on the slide.
  if (!element) editor.setSelection({ kind: 'none' });
  return editor.exec({
    type: 'addComment',
    text,
    author,
    ...(element && { nodeId: element.id }),
    ...(element && draft.range && quoteOf(element) === draft.text && { range: draft.range }),
  });
}

/**
 * What the panel showed of a thread, so a command refuses to act on another one. Not its
 * `identity`: the editor counts those its own way, unlike `readCommentThreads`.
 */
const shown = ({ thread: { id, author, date, text } }: PptxThread) => ({
  commentId: id,
  expect: { author, date, text },
});

export const replyToComment = (editor: PptxEditorInstance, thread: PptxThread, text: string, author: string) =>
  editor.exec({ type: 'replyToComment', ...shown(thread), text, author });

export const resolveComment = (editor: PptxEditorInstance, thread: PptxThread, resolved: boolean) =>
  editor.exec({ type: resolved ? 'resolveComment' : 'reopenComment', ...shown(thread) });

export const deleteComment = (editor: PptxEditorInstance, thread: PptxThread) =>
  editor.exec({ type: 'deleteComment', ...shown(thread) });

/** Shows a thread's slide, with the commented text or shape selected. */
export function showThread(editor: PptxEditorInstance, { slide, thread: { anchor } }: PptxThread): void {
  goToSlide(editor, slide);
  if (anchor.kind === 'text') {
    editor.setSelection({ kind: 'text', nodeId: anchor.nodeId, anchor: anchor.start, focus: anchor.end });
  } else if (anchor.kind === 'shape') {
    editor.setSelection({ kind: 'shapes', nodeIds: [anchor.nodeId] });
  }
}

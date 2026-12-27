/**
 * `[[tag]]` in the text of a doc, drawn as the tag, and `#` to add one.
 *
 * The document keeps an ordinary wiki link, so the file does too; the tag is
 * only how the link looks once its name is known to be a tag. It behaves as one
 * piece: the caret never rests inside it, and what removes a part removes it all.
 */
import { closeHistory } from '@milkdown/prose/history';
import { Fragment, Slice, type Node as PMNode, type Schema } from '@milkdown/prose/model';
import { Plugin, PluginKey, TextSelection, type EditorState, type Transaction } from '@milkdown/prose/state';
import { Mapping } from '@milkdown/prose/transform';
import { Decoration, DecorationSet, type EditorView } from '@milkdown/prose/view';
import { TAG_PATTERN } from '@sdk/tags/grammar';
import { iconDataUriForType } from '@src/components/graph-view/icons/iconToDataUri';
import { MAX_SUGGESTIONS } from '@src/components/tags/TagInput';
import { leaf } from '@src/components/tags/tag-browser-model';
import { timesNamed, wikiHref, wikiNameOf } from '../source-text';

const LINK = 'link';

interface Mention {
  from: number;
  to: number;
  tag: string;
}

/** A tag being typed: from its `#`, or from the caret when the toolbar's button opened the list. */
interface Typing {
  from: number;
  hash: boolean;
  query: string;
  /** Esc closes the list for the rest of this word. */
  closed: boolean;
}

/** The tags offered for what is typed from `from` to the caret, or to the end of what is selected. */
export interface TagOffer {
  from: number;
  names: string[];
  selected: number;
}

export interface TagMentions {
  /** The names that are tags. Absent until they are read. */
  names?: ReadonlySet<string>;
  /** The doc links to what could be a tag, or one is being typed: the names are needed. */
  wanted: boolean;
  mentions: Mention[];
  decorations: DecorationSet;
  typing: Typing | null;
  offer: TagOffer | null;
}

interface Change {
  /** Absent when they are not changed; undefined when they are not known. */
  names?: ReadonlySet<string> | undefined;
  open?: true;
  close?: true;
  select?: number;
}

export const tagMentionsKey = new PluginKey<TagMentions>('flowpad-tag-mentions');

/** The names to offer for `query`: those whose last part starts with it first, then the others that contain it. */
export function offeredTags(names: Iterable<string>, query: string): string[] {
  const typed = query.toLowerCase();
  const later = (name: string) => Number(!leaf(name).startsWith(typed));
  return [...names]
    .filter((name) => name.includes(typed))
    .sort((a, b) => later(a) - later(b) || a.localeCompare(b))
    .slice(0, MAX_SUGGESTIONS);
}

/** The links of the doc: which are tags, and whether there is a link to what could be one (`wanted`). */
function read(doc: PMNode, names: ReadonlySet<string> | undefined) {
  const mentions: Mention[] = [];
  const decorations: Decoration[] = [];
  let wanted = false;
  doc.descendants((node, pos) => {
    const href = node.isText && node.marks.find((mark) => mark.type.name === LINK)?.attrs.href;
    const tag = href && wikiNameOf(href);
    if (!tag || !TAG_PATTERN.test(tag)) return;
    wanted = true;
    if (!names?.has(tag)) return;
    const times = timesNamed(node.text!, tag);
    const size = node.nodeSize / (times || 1);
    for (let from = pos; from < pos + node.nodeSize; from += size) {
      const shown = from + (times ? tag.length - leaf(tag).length : 0);
      if (shown > from) decorations.push(Decoration.inline(from, shown, { class: 'tag-mention-path' }));
      decorations.push(
        Decoration.inline(shown, from + size, {
          class: 'tag-mention',
          'data-tag': tag,
          title: tag,
          dir: 'auto', // the icon before the words, whatever the direction of the line
          spellcheck: 'false',
          style: `--tag-icon: url("${iconDataUriForType('tag')}")`,
        }),
      );
      mentions.push({ from, to: from + size, tag });
    }
  });
  return { mentions, decorations: DecorationSet.create(doc, decorations), wanted };
}

/** A word that starts with `#` and a letter, right before the caret. */
const HASH_WORD = /(?:^|[\s([{"'“‘«/—–-])#(\p{L}[\p{L}\p{N}._-]*)$/u;
const WORD = /^[\p{L}\p{N}._-]*$/u;

function typingAfter(tr: Transaction, was: Typing | null, state: EditorState): Typing | null {
  const { selection, doc } = state;
  if (!(selection instanceof TextSelection) || !selection.$from.sameParent(selection.$to)) return null;
  const { $from, from: caret, empty } = selection;
  const block = $from.start();
  if (was) {
    const from = tr.mapping.map(was.from, was.hash ? 1 : -1);
    const word = from >= block && from <= caret ? doc.textBetween(from, caret, '', '\ufffc') : ' ';
    const query = was.hash ? word.slice(1) : word;
    if (was.hash ? empty && HASH_WORD.test(word) : WORD.test(word)) return { ...was, from, query };
  }
  if (!tr.docChanged || !empty || $from.parent.type.spec.code) return null;
  const query = HASH_WORD.exec(doc.textBetween(block, caret, '', '\ufffc'))?.[1];
  if (!query) return null;
  const from = caret - query.length - 1;
  const marks = doc.nodeAt(from)?.marks ?? [];
  if (marks.some((mark) => mark.type.name === LINK || mark.type.spec.code)) return null;
  return { from, hash: true, query, closed: false };
}

function next(tr: Transaction, was: TagMentions, state: EditorState): TagMentions {
  const change = tr.getMeta(tagMentionsKey) as Change | undefined;
  if (!change && !tr.docChanged && !tr.selectionSet) return was;
  const names = change && 'names' in change ? change.names : was.names;
  const drawn = tr.docChanged || names !== was.names ? read(state.doc, names) : was;

  let typing = typingAfter(tr, was.typing, state);
  if (change?.open) typing = { from: state.selection.from, hash: false, query: '', closed: false };
  if (change?.close) typing = typing?.hash ? { ...typing, closed: true } : null;

  let offer: TagOffer | null = null;
  if (typing && !typing.closed && names) {
    const same = !!was.offer && was.typing?.query === typing.query && names === was.names;
    const offered = same ? was.offer!.names : offeredTags(names, typing.query);
    const selected = change?.select ?? (same ? was.offer!.selected : 0);
    if (offered.length) offer = { from: typing.from, names: offered, selected };
  }
  return {
    names,
    wanted: was.wanted || drawn.wanted || !!typing,
    mentions: drawn.mentions,
    decorations: drawn.decorations,
    typing,
    offer,
  };
}

const linkTo = (schema: Schema, tag: string) => schema.marks[LINK].create({ href: wikiHref(tag) });

/** Whether what is typed at `pos` lands right beside a mention. */
const beside = (mentions: Mention[], pos: number) => mentions.some(({ from, to }) => pos === from || pos === to);

/** Keep every mention one piece after an edit or a move of the caret, and text typed beside or over it out of its link. */
function mend(trs: readonly Transaction[], old: EditorState, state: EditorState): Transaction | null {
  const before = tagMentionsKey.getState(old)!.mentions;
  const { mentions, names } = tagMentionsKey.getState(state)!;
  const { tr } = state;
  const done = new Mapping();
  trs.forEach(({ mapping }) => done.appendMapping(mapping));

  for (const { from, to, tag } of done.maps.length ? [...before].reverse() : []) {
    const [start, end] = [done.mapResult(from, 1), done.mapResult(to, -1)];
    if (start.pos >= end.pos || state.doc.textBetween(start.pos, end.pos) === old.doc.textBetween(from, to)) continue;
    // Cut at both ends it is gone, and what stands there took its place (typed over it, an undo): no part of its link.
    if (start.deletedAfter && end.deletedBefore) tr.removeMark(start.pos, end.pos, linkTo(state.schema, tag));
    else tr.delete(start.pos, end.pos);
  }

  const { selection } = tr;
  if (selection instanceof TextSelection) {
    const now = tr.docChanged ? read(tr.doc, names).mentions : mentions;
    // Out of the mention on the side the caret was going to.
    const out = (pos: number, was: number) => {
      const inside = now.find(({ from, to }) => pos > from && pos < to);
      return !inside ? pos : pos < was ? inside.from : inside.to;
    };
    const head = out(selection.head, done.map(old.selection.head));
    const anchor = selection.empty ? head : out(selection.anchor, selection.head);
    if (head !== selection.head || anchor !== selection.anchor) tr.setSelection(TextSelection.create(tr.doc, anchor, head));
    if (tr.selection.empty && beside(now, head)) tr.removeStoredMark(state.schema.marks[LINK]);
  }
  return tr.docChanged || tr.selectionSet || tr.storedMarksSet ? tr : null;
}

const change = (view: EditorView, what: Change) =>
  view.dispatch(view.state.tr.setMeta(tagMentionsKey, what).setMeta('addToHistory', false));

export const setTagNames = (view: EditorView, names: ReadonlySet<string> | undefined) => change(view, { names });
export const closeTagList = (view: EditorView) => change(view, { close: true });
export const selectTag = (view: EditorView, index: number) => change(view, { select: index });

/** The toolbar's button: the list at the caret, over every tag. What is picked replaces what is selected. */
export function openTagList(view: EditorView): void {
  view.focus();
  change(view, { open: true });
}

/** Puts `tag` where it was being typed, as a link, with the caret right after it. */
export function pickTag(view: EditorView, tag: string): void {
  const { offer } = tagMentionsKey.getState(view.state)!;
  if (!offer) return;
  const { doc, schema, selection } = view.state;
  const marks = linkTo(schema, tag).addToSet(doc.resolve(offer.from).marks());
  const tr = view.state.tr.replaceWith(offer.from, selection.to, schema.text(tag, marks));
  tr.setSelection(TextSelection.create(tr.doc, offer.from + tag.length)).setMeta(tagMentionsKey, { close: true });
  view.dispatch(closeHistory(tr).scrollIntoView());
}

const unlinked = (content: Fragment): Fragment =>
  Fragment.fromArray(
    content.content.map((node) =>
      node.isText ? node.mark(node.type.schema.marks[LINK].removeFromSet(node.marks)) : node.copy(unlinked(node.content)),
    ),
  );

/** `onChange`: what the app shows or reads for the document changed (`offer`, `wanted`). */
export function createTagMentionsPlugin(onChange: (view: EditorView, now: TagMentions) => void = () => {}) {
  return new Plugin<TagMentions>({
    key: tagMentionsKey,
    state: {
      init: (_config, state: EditorState) => ({ ...read(state.doc, undefined), typing: null, offer: null }),
      apply: (tr, was, _old, state) => next(tr, was, state),
    },
    appendTransaction: mend,
    view: (view) => {
      onChange(view, tagMentionsKey.getState(view.state)!);
      return {
        update(view, old) {
          const [was, now] = [tagMentionsKey.getState(old)!, tagMentionsKey.getState(view.state)!];
          if (was.offer !== now.offer || was.wanted !== now.wanted) onChange(view, now);
        },
      };
    },
    props: {
      decorations: (state) => tagMentionsKey.getState(state)?.decorations,
      handleKeyDown(view, event) {
        const { offer } = tagMentionsKey.getState(view.state)!;
        if (!offer || view.composing || event.shiftKey || event.altKey || event.metaKey || event.ctrlKey) return false;
        const { names, selected } = offer;
        if (event.key === 'ArrowDown') selectTag(view, (selected + 1) % names.length);
        else if (event.key === 'ArrowUp') selectTag(view, (selected + names.length - 1) % names.length);
        else if (event.key === 'Enter') pickTag(view, names[selected]);
        else if (event.key === 'Escape') closeTagList(view);
        else return false;
        return true;
      },
      // Pasted plain text takes the marks at the caret, which beside a mention are the link's.
      transformPasted(slice, view, plain) {
        const { mentions } = tagMentionsKey.getState(view.state)!;
        if (!plain || !beside(mentions, view.state.selection.from)) return slice;
        return new Slice(unlinked(slice.content), slice.openStart, slice.openEnd);
      },
      // Nothing is dropped into the middle of a mention.
      handleDrop(view, event) {
        const pos = view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos ?? -1;
        return tagMentionsKey.getState(view.state)!.mentions.some(({ from, to }) => pos > from && pos < to);
      },
    },
  });
}

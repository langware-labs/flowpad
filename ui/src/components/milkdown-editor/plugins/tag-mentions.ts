/**
 * `[[tag]]` in the text of a doc, drawn as the tag, and where one is being added: at a `#`, or where the button was
 * pressed. The menu that adds it is the app's (`tags/quick/`); this only says where it is open.
 *
 * The document keeps an ordinary wiki link, so the file does too; the tag is
 * only how the link looks once its name is known to be a tag. It behaves as one
 * piece: the caret never rests inside it, and what removes a part removes it all.
 */
import { closeHistory } from '@milkdown/prose/history';
import { Fragment, Slice, type Mark, type Node as PMNode, type Schema } from '@milkdown/prose/model';
import { Plugin, PluginKey, TextSelection, type EditorState, type Transaction } from '@milkdown/prose/state';
import { Mapping } from '@milkdown/prose/transform';
import { Decoration, DecorationSet, type EditorView } from '@milkdown/prose/view';
import { TAG_PATTERN, toTag } from '@sdk/tags/grammar';
import { iconDataUriForType } from '@src/components/graph-view/icons/iconToDataUri';
import { leaf } from '@src/components/tags/tag-browser-model';
import { timesNamed, wikiHref, wikiNameOf } from '../source-text';

const LINK = 'link';

interface Mention {
  from: number;
  to: number;
  tag: string;
}

/** Where the tag menu is open, and what the tag it adds takes the place of. */
export interface TagPlace {
  from: number;
  to: number;
  /** What is typed after the `#`. Absent, the button was pressed: the menu has a field of its own. */
  typed?: string;
}

export interface TagMentions {
  /** The names that are tags. Absent until they are read. */
  names?: ReadonlySet<string>;
  /** The doc links to what could be a tag, or one is being added: the names are needed. */
  wanted: boolean;
  mentions: Mention[];
  decorations: DecorationSet;
  place: TagPlace | null;
  /** Where the `#` of the word is that the menu was closed for. */
  closed: number | null;
}

interface Change {
  /** Absent when they are not changed; undefined when they are not known. */
  names?: ReadonlySet<string> | undefined;
  open?: TagPlace;
  close?: true;
}

export const tagMentionsKey = new PluginKey<TagMentions>('flowpad-tag-mentions');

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

const isLink = (mark: Mark) => mark.type.name === LINK;
/** Where a tag cannot be: in a link, and in code. */
const isTaken = (mark: Mark) => isLink(mark) || !!mark.type.spec.code;

/** The word after a `#` that the caret is at the end of. */
function hashWord({ selection, doc }: EditorState): TagPlace | null {
  const { $from, from: to, empty } = selection;
  if (!empty || !$from.parent.isTextblock || $from.parent.type.spec.code) return null;
  const typed = HASH_WORD.exec(doc.textBetween($from.start(), to, '', '\ufffc'))?.[1];
  const from = to - (typed?.length ?? 0) - 1;
  return typed && toTag(typed) && !doc.nodeAt(from)?.marks.some(isTaken) ? { from, to, typed } : null;
}

/** Where the button was pressed, for as long as what is there stays. */
function askedPlace(tr: Transaction, place: TagPlace | null): TagPlace | null {
  if (!place || place.typed !== undefined) return null;
  const [from, to] = [tr.mapping.mapResult(place.from, 1), tr.mapping.mapResult(place.to, -1)];
  return from.deletedAcross || to.deletedAcross ? null : { from: from.pos, to: Math.max(from.pos, to.pos) };
}

function next(tr: Transaction, was: TagMentions, state: EditorState): TagMentions {
  const change = tr.getMeta(tagMentionsKey) as Change | undefined;
  if (!change && !tr.docChanged && !tr.selectionSet) return was;
  const names = change && 'names' in change ? change.names : was.names;
  const drawn = tr.docChanged || names !== was.names ? read(state.doc, names) : was;

  const { place: old } = was;
  const word = hashWord(state);
  const closedAt = change?.close && old?.typed !== undefined ? old.from : was.closed;
  const closed = closedAt !== null && word?.from === tr.mapping.map(closedAt, 1) ? word.from : null;
  // It opens by typing: a caret that only moves to such a word opens nothing.
  const goesOn = tr.docChanged || (old?.typed !== undefined && old.from === word?.from);
  const typed = goesOn && closed === null ? word : null;
  const place = change?.close ? null : (change?.open ?? askedPlace(tr, old) ?? typed);
  return {
    names,
    wanted: was.wanted || drawn.wanted || !!place,
    mentions: drawn.mentions,
    decorations: drawn.decorations,
    place,
    closed,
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
export const closeTagMenu = (view: EditorView) => change(view, { close: true });

const placeOf = (state: EditorState) => tagMentionsKey.getState(state)?.place ?? null;

/** What is selected, without the spaces around it; null where a tag cannot be. */
function selectedPlace(state: EditorState): TagPlace | null {
  const { selection, doc } = state;
  const { $from, $to, from, to } = selection;
  if (!(selection instanceof TextSelection) || !$from.sameParent($to) || $from.parent.type.spec.code) return null;
  const { names } = tagMentionsKey.getState(state) ?? {};
  // A tag can take the place of another.
  const isTag = (mark: Mark) => isLink(mark) && !!names?.has(wikiNameOf(mark.attrs.href as string) ?? '');
  const taken = (node?: PMNode | null) => (node?.marks ?? []).filter((mark) => isTaken(mark) && !isTag(mark));
  if (selection.empty) {
    const after = taken($from.nodeAfter);
    return taken($from.nodeBefore).some((mark) => mark.isInSet(after)) ? null : { from, to };
  }
  let free = true;
  doc.nodesBetween(from, to, (node) => void (free &&= !node.isInline || (node.isText && !taken(node).length)));
  const words = doc.textBetween(from, to);
  if (!free || /[[\]]/.test(words)) return null; // `[[tag|words]]` cannot hold a bracket
  const start = from + words.length - words.trimStart().length;
  return { from: start, to: start + words.trim().length };
}

export const canAddTag = (state: EditorState) => !!selectedPlace(state);

/** The button: the menu at the caret, or at what is selected. */
export function openTagMenu(view: EditorView): void {
  const place = selectedPlace(view.state);
  if (place) change(view, { open: place });
}

/** The words the tag is added to; none at a `#` or a caret. */
export function wordsAt(state: EditorState): string {
  const place = placeOf(state);
  return place && place.typed === undefined ? state.doc.textBetween(place.from, place.to) : '';
}

/** The marks that all of `from`–`to` has. */
function sharedMarks(doc: PMNode, from: number, to: number): readonly Mark[] {
  let shared: readonly Mark[] | null = null;
  doc.nodesBetween(from, to, (node) => {
    if (node.isText) shared = shared ? shared.filter((mark) => mark.isInSet(node.marks)) : node.marks;
  });
  return shared ?? [];
}

/**
 * Puts `tag` where the menu is open, as a link, with the caret right after it. Words that were selected stay as its
 * text, unless they only say its name, or that of the tag it takes the place of.
 */
export function pickTag(view: EditorView, tag: string): void {
  const { place, mentions, names } = tagMentionsKey.getState(view.state)!;
  if (!place) return;
  const { from, to } = place;
  const { doc, schema } = view.state;
  const words = wordsAt(view.state);
  const named = [tag, leaf(tag), mentions.find((mention) => mention.from === from && mention.to === to)?.tag];
  const text = !words || named.includes(words) ? tag : words;
  const marks = words ? sharedMarks(doc, from, to) : doc.resolve(from).marks();
  const tr = view.state.tr.replaceWith(from, to, schema.text(text, linkTo(schema, tag).addToSet(marks)));
  // A new tag is known from here on, not once the names are read again: what is typed next is not part of it.
  const now: Change = { close: true, names: new Set(names).add(tag) };
  tr.setSelection(TextSelection.create(tr.doc, from + text.length)).setMeta(tagMentionsKey, now);
  view.dispatch(closeHistory(tr).scrollIntoView());
}

const unlinked = (content: Fragment): Fragment =>
  Fragment.fromArray(
    content.content.map((node) =>
      node.isText ? node.mark(node.type.schema.marks[LINK].removeFromSet(node.marks)) : node.copy(unlinked(node.content)),
    ),
  );

/** What the menu can take while its text is typed here, besides Escape. */
const MENU_KEYS = new Set(['ArrowDown', 'ArrowUp', 'Enter']);

/**
 * `onChange`: what the app shows or reads for the document changed (`place`, `wanted`). `onKey`: a key for the menu
 * while its text is typed here; whether it took it.
 */
export function createTagMentionsPlugin(
  onChange: (view: EditorView, now: TagMentions) => void = () => {},
  onKey: (view: EditorView, event: KeyboardEvent) => boolean = () => false,
) {
  return new Plugin<TagMentions>({
    key: tagMentionsKey,
    state: {
      init: (_config, state: EditorState) => ({ ...read(state.doc, undefined), place: null, closed: null }),
      apply: (tr, was, _old, state) => next(tr, was, state),
    },
    appendTransaction: mend,
    view: (view) => {
      onChange(view, tagMentionsKey.getState(view.state)!);
      return {
        update(view, old) {
          const [was, now] = [tagMentionsKey.getState(old)!, tagMentionsKey.getState(view.state)!];
          if (was.place !== now.place || was.wanted !== now.wanted) onChange(view, now);
        },
      };
    },
    props: {
      decorations(state) {
        const { place, decorations } = tagMentionsKey.getState(state)!;
        if (!place || place.typed !== undefined || place.from === place.to) return decorations;
        // The browser stops drawing what is selected once the focus is in the menu.
        return decorations.add(state.doc, [Decoration.inline(place.from, place.to, { class: 'tag-place' })]);
      },
      handleKeyDown(view, event) {
        if (placeOf(view.state)?.typed === undefined || view.composing) return false;
        if (event.shiftKey || event.altKey || event.metaKey || event.ctrlKey) return false;
        if (event.key !== 'Escape') return MENU_KEYS.has(event.key) && onKey(view, event);
        closeTagMenu(view);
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

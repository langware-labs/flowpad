/**
 * The small DOM primitives every fence renderer needs.
 *
 * Renderers build plain DOM — one React root per fence, mounted and unmounted
 * by a ProseMirror NodeView, is a lifecycle hazard for cards this static — so
 * they all want the same few things: an element factory, lucide icons as
 * markup, and a click-to-edit value.
 *
 * Icons go through `renderToStaticMarkup` rather than transcribed path data.
 * Hand-copying lucide paths drifts: the first version of the interface card's
 * icon constant was already a stale revision of `file-code`. This is the same
 * escape hatch `graph-view/icons/iconToDataUri.ts` uses to get a lucide icon
 * outside a React tree.
 */

import { Plus, type LucideIcon } from 'lucide-react';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

import { TagChip } from '@src/components/tags/tag-chip';

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

const tagChips = new Map<string, string>();

/** The app's tag chip for `name`, as markup. Kept per name and size: a doc draws one per block. */
export function tagChipMarkup(name: string, size: 'sm' | 'lg' = 'sm'): string {
  const key = `${size}\u0000${name}`;
  let markup = tagChips.get(key);
  if (markup == null) {
    markup = renderToStaticMarkup(createElement(TagChip, { name, size }));
    tagChips.set(key, markup);
  }
  return markup;
}

/** Markup for a decorative lucide icon. Call at module scope — it is not cheap. */
export function iconMarkup(icon: LucideIcon, size = 12): string {
  return renderToStaticMarkup(createElement(icon, { width: size, height: size, 'aria-hidden': true }));
}

/** A button that is only an icon; `label` is its tooltip and its name. */
export function iconButton(className: string, testId: string, label: string, markup: string, onClick: () => void): HTMLButtonElement {
  const button = el('button', className);
  button.type = 'button';
  button.setAttribute('data-testid', testId);
  button.setAttribute('aria-label', label);
  button.title = label;
  button.innerHTML = markup;
  button.addEventListener('click', onClick);
  return button;
}

export const ADD_ICON = iconMarkup(Plus);

/** The row at the end of a list that adds one more. */
export function addButton(testId: string, label: string, onClick: () => void): HTMLButtonElement {
  const button = el('button', 'lw-card-add');
  button.type = 'button';
  button.setAttribute('data-testid', testId);
  button.innerHTML = ADD_ICON;
  button.appendChild(el('span', '', label));
  button.addEventListener('click', onClick);
  return button;
}

/**
 * A click-to-edit value.
 *
 * `contenteditable` on a descendant of the (non-editable) preview pane creates
 * an editable island the host editor ignores — the NodeView's `stopEvent` and
 * `ignoreMutation` keep ProseMirror out of this subtree entirely, so typing
 * here never reaches the outer document.
 *
 * Enter commits, Escape reverts, blur commits. An edit that doesn't change
 * anything commits nothing. Select-all selects the field, not the document.
 *
 * A `multiline` value (a sentence that may run over several lines) keeps Enter
 * for a new line; Cmd/Ctrl+Enter or a click away commits it.
 *
 * `draw` formats the value while it is read (the node's `textContent` must stay the value); it is raw text while
 * it is edited.
 */
export function editable(
  className: string,
  value: string,
  testId: string,
  canEdit: boolean,
  onCommit: (next: string) => void,
  options: { multiline?: boolean; draw?: (node: HTMLElement, text: string) => void } = {},
): HTMLElement {
  const draw = options.draw ?? ((node, text) => (node.textContent = text));
  // Read-only host (the vibe display, any `view` mode asset): draw the value as
  // plain text. The controls sit in a `contenteditable="false"` pane, outside
  // ProseMirror's own editable check, so nothing else would stop a user from
  // editing a document they are only meant to be reading.
  if (!canEdit) {
    const readonly = el('span', className);
    draw(readonly, value);
    readonly.setAttribute('data-testid', testId);
    return readonly;
  }

  const node = el('span', `${className} fence-editable`);
  // setAttribute, not the `contentEditable` IDL property: the property does not
  // reflect to the attribute in jsdom, so component tests could not observe it.
  // `plaintext-only` makes Enter a line break in the text itself, not a wrapping element, so
  // `textContent` is what was typed, line breaks included.
  node.setAttribute('contenteditable', options.multiline ? 'plaintext-only' : 'true');
  node.spellcheck = false;
  node.setAttribute('role', 'textbox');
  node.setAttribute('data-testid', testId);

  const show = () => draw(node, value);
  show();
  if (options.draw) rawWhileEdited(node);

  const commit = () => {
    if (node.dataset.moving != null) return;
    const next = (node.textContent ?? '').trim();
    // An emptied field would delete the key from the YAML; treat it as a
    // mistake and restore rather than silently dropping the author's data.
    if (!next || next === value) {
      show(); // also normalizes away stray whitespace
      return;
    }
    value = next;
    show();
    onCommit(next);
  };

  node.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a') {
      // Select-all means "all of this field". Left to the browser it selects the
      // whole document around the field and hands focus to the host editor, and
      // the next key typed replaces the document.
      event.preventDefault();
      node.ownerDocument.getSelection()?.selectAllChildren(node);
    } else if (event.key === 'Enter' && (!options.multiline || event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      node.blur();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      show();
      node.blur();
    }
  });
  node.addEventListener('blur', commit);

  return node;
}

/** Turn the formatted `node` into its raw text, the caret where it was, once it is being edited. */
function rawWhileEdited(node: HTMLElement): void {
  const write = () => {
    if (!node.firstElementChild) return; // nothing is formatted
    const caret = textCaret(node);
    node.replaceChildren(node.textContent ?? '');
    placeCaret(node, caret);
  };
  // The raw text is longer: under a pressed mouse it would move away from the word being clicked or selected.
  let pressed = false;
  node.addEventListener('mousedown', (event) => {
    // The first click of a double click moved the words: select the one the caret is on, not the one there now.
    const word = event.detail === 2 ? wordAt(node.textContent ?? '', textCaret(node)[0]) : null;
    if (word) {
      event.preventDefault();
      placeCaret(node, word);
    }
    pressed = true;
    const release = () => {
      pressed = false;
      if (node.ownerDocument.activeElement === node) write();
    };
    node.ownerDocument.addEventListener('mouseup', release, { once: true, capture: true });
  });
  node.addEventListener('focus', () => {
    if (!pressed) write();
  });
}

/** Where the word at `at`, or the one that ends there, starts and ends. */
function wordAt(text: string, at: number): readonly [number, number] | null {
  const words = new Intl.Segmenter(undefined, { granularity: 'word' }).segment(text);
  const word = [words.containing(at), words.containing(at - 1)].find((part) => part?.isWordLike);
  return word ? [word.index, word.index + word.segment.length] : null;
}

/** Lay the text out in its own language's direction, whatever the document's is. */
export function ownDirection<T extends HTMLElement>(node: T): T {
  node.dir = 'auto';
  return node;
}

/** Mark `field` as the one a redraw finds again by `key`: what is being written, not where on the card it is. */
export function keepAs<T extends HTMLElement>(field: T, key: string): T {
  field.dataset.keep = key;
  return field;
}

/**
 * Run `swap`, which draws `pane` anew, and put the caret back in the field it was in (`keepAs`).
 * A sentence being typed comes along with it: it is not in the document yet, only in the field. A button only gets
 * the focus back.
 */
export function keepFocus(pane: HTMLElement, swap: () => void): void {
  const active = document.activeElement;
  const field = active instanceof HTMLElement && active.dataset.keep && pane.contains(active) ? active : null;
  if (!field) {
    swap();
    return;
  }
  const input = field instanceof HTMLTextAreaElement ? field : null;
  const caret = input ? ([input.selectionStart, input.selectionEnd] as const) : textCaret(field);
  field.dataset.moving = ''; // leaving the page is not leaving the field: nothing is committed
  swap();
  const found = [...pane.querySelectorAll<HTMLElement>('[data-keep]')].filter((el) => el.dataset.keep === field.dataset.keep);
  const again = found.find((el) => el.dataset.testid === field.dataset.testid) ?? found[0];
  if (!again) return;
  if (!input && !field.hasAttribute('contenteditable')) {
    again.focus({ preventScroll: true });
    return;
  }
  if (!input) again.textContent = field.textContent;
  again.focus({ preventScroll: true });
  if (again instanceof HTMLTextAreaElement) again.setSelectionRange(...caret);
  else placeCaret(again, caret);
}

/** Select from one place to the other in the text of `field`, which is one text node. */
function placeCaret(field: HTMLElement, [from, to]: readonly [number, number]): void {
  const text = field.firstChild;
  if (text) field.ownerDocument.getSelection()?.setBaseAndExtent(text, from, text, to);
}

/** Where the selection starts and ends in the text of `field`. */
function textCaret(field: HTMLElement): readonly [number, number] {
  const length = field.textContent?.length ?? 0;
  const selection = field.ownerDocument.getSelection();
  if (!selection?.rangeCount) return [length, length];
  const range = selection.getRangeAt(0);
  if (!field.contains(range.startContainer) || !field.contains(range.endContainer)) return [length, length];
  const upTo = (node: Node, offset: number) => {
    const before = field.ownerDocument.createRange();
    before.selectNodeContents(field);
    before.setEnd(node, offset);
    return before.toString().length;
  };
  return [upTo(range.startContainer, range.startOffset), upTo(range.endContainer, range.endOffset)];
}

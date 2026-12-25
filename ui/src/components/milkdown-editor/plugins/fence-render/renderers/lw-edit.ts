/**
 * Edits to an lw block's YAML, made from its card.
 *
 * Like `interface-edit.ts`, an edit goes through `yaml`'s Document API rather
 * than regenerating the block: only the edited value changes, and the author's
 * comments, key order and quoting of everything else survive.
 */

import { isMap, isScalar, isSeq, parseDocument, type Document, YAMLMap, YAMLSeq } from 'yaml';

import type { LwBasis, LwException } from './lw-schema';
import { cleanText, setText, textNode } from './yaml-text';

/** What a statements card can change in its block. */
export type LwEdit =
  /** Replace one statement's sentence; a proposed one becomes `stated`. `statement` is its index in the block's `statements` list. */
  | { kind: 'text'; statement: number; text: string }
  /** Change one statement's basis (picked on its badge). */
  | { kind: 'basis'; statement: number; basis: LwBasis }
  /** Add a statement: before the one at index `at`, or at the end of the list. */
  | { kind: 'add'; text: string; at?: number }
  /** Remove a statement, with its issues and files. A block keeps at least one. */
  | { kind: 'delete'; statement: number }
  /** Move a statement, with its issues and files, from index `from` to index `to` (dragged on the card). */
  | { kind: 'move'; from: number; to: number }
  /** Save one of a statement's exceptions: the one at index `at`, or a new one (`null`) at the end. */
  | { kind: 'exception'; statement: number; at: number | null; value: LwException }
  /** Remove one of a statement's exceptions. */
  | { kind: 'exception-delete'; statement: number; at: number }
  /** Add a tag the block depends on (`was: null`), take one off (`now: null`), or put one in the place of another. */
  | { kind: 'link'; was: string | null; now: string | null };

/**
 * Apply `edit` to the block's source.
 *
 * A source that does not parse, or a statement that is no longer there (the
 * card may be one render behind the document), returns the source unchanged:
 * doing nothing is better than corrupting the block.
 */
export function applyLwEdit(source: string, edit: LwEdit): string {
  const doc = parseDocument(source);
  if (doc.errors.length) return source;
  const statements = doc.get('statements', true);
  if (!isSeq(statements)) return source;

  if (edit.kind === 'link') {
    if (!editLink(doc, edit)) return source;
  } else if (edit.kind === 'add') {
    // A statement added on the card is the owner's: `stated`.
    const items = statements.items;
    items.splice(edit.at ?? items.length, 0, doc.createNode({ text: textNode(edit.text), basis: 'stated' }));
  } else if (edit.kind === 'move') {
    const items = statements.items;
    const { from, to } = edit;
    if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return source;
    const [moved] = items.splice(from, 1);
    items.splice(to, 0, moved);
  } else if (edit.kind === 'delete') {
    // An empty list is not a block; the last statement goes with the block (Code tab, `flow tag drop`).
    if (statements.items.length < 2 || !statements.delete(edit.statement)) return source;
  } else if (edit.kind === 'basis') {
    // The scalar keeps its node, so a comment on its line stays put.
    const node = statements.getIn([edit.statement, 'basis'], true);
    if (!isScalar(node)) return source;
    node.value = edit.basis;
  } else if (edit.kind === 'exception' || edit.kind === 'exception-delete') {
    if (!editException(statements.items[edit.statement], edit)) return source;
  } else {
    const node = statements.getIn([edit.statement, 'text'], true);
    if (!isScalar(node) || typeof node.value !== 'string') return source;
    setText(node, edit.text);
    // A proposal the owner puts in their own words is the owner's.
    const basis = statements.getIn([edit.statement, 'basis'], true);
    if (isScalar(basis) && basis.value === 'proposed') basis.value = 'stated';
  }
  // `lineWidth: 0`: a sentence is written on one line, exactly as typed, never folded.
  return doc.toString({ flowCollectionPadding: false, lineWidth: 0 });
}

/** Change one tag of `depends_on`, or say (`false`) that there is nothing to change. The list comes right after the tag. */
function editLink(doc: Document, { was, now }: Extract<LwEdit, { kind: 'link' }>): boolean {
  const block = doc.contents;
  if (!isMap(block)) return false;
  const kept = block.get('depends_on', true) as unknown;
  const list = isSeq(kept) ? kept : new YAMLSeq();
  const place = (tag: string) => list.items.findIndex((node) => isScalar(node) && node.value === tag);
  const at = was == null ? list.items.length : place(was);
  if (at < 0 || (now != null && place(now) >= 0)) return false;
  if (now == null) list.items.splice(at, 1);
  else {
    const node = list.items[at];
    // The scalar keeps its node, so a comment on its line stays put.
    if (isScalar(node)) node.value = now;
    else list.items.push(doc.createNode(now));
  }
  if (!list.items.length) block.delete('depends_on');
  else if (list !== kept) {
    block.delete('depends_on'); // an empty `depends_on:`
    const tag = block.items.findIndex((pair) => isScalar(pair.key) && pair.key.value === 'tag');
    block.items.splice(tag + 1, 0, doc.createPair('depends_on', list));
  }
  return true;
}

/** Change one exception of `statement`, or say (`false`) that it is not there to change. */
function editException(statement: unknown, edit: Extract<LwEdit, { kind: 'exception' | 'exception-delete' }>): boolean {
  if (!isMap(statement)) return false;
  let list = statement.get('exceptions', true) as unknown;
  if (edit.kind === 'exception-delete') {
    if (!isSeq(list) || !list.items[edit.at]) return false;
    list.items.splice(edit.at, 1);
    if (!list.items.length) statement.delete('exceptions');
    return true;
  }
  if (edit.at != null) {
    const item = isSeq(list) ? list.items[edit.at] : null;
    if (!isMap(item)) return false;
    writeException(item, edit.value);
    return true;
  }
  if (!isSeq(list) || !list.items.length) {
    list = new YAMLSeq();
    statement.set('exceptions', list);
  }
  const item = new YAMLMap();
  writeException(item, edit.value);
  (list as YAMLSeq).items.push(item);
  return true;
}

/** Write what changed and nothing else, so comments and the way the rest is written stay. An empty field is removed. */
function writeException(item: YAMLMap, value: LwException): void {
  for (const name of ['text', 'why'] as const) {
    const next = value[name];
    const node = item.get(name, true);
    if (!next) item.delete(name);
    else if (!isScalar(node)) item.set(name, textNode(next));
    else if (node.value !== cleanText(next)) setText(node, next);
  }
  const files = item.get('about', true) as unknown;
  const written = isSeq(files) ? files.items : [];
  const words = written.map((node) => (isScalar(node) ? node.value : node));
  if (words.length === value.about.length && words.every((word, i) => word === value.about[i])) return;
  if (!value.about.length) {
    item.delete('about');
    return;
  }
  const list = isSeq(files) ? files : new YAMLSeq();
  list.items = value.about.map((path) => written[words.indexOf(path)] ?? textNode(path));
  if (list !== files) item.set('about', list);
}

/**
 * An edit to one top-level field of a block, made from its card: a `card`'s field, a statements block's tag.
 *
 * Like `lw-edit.ts`, it goes through `yaml`'s Document API: only the edited
 * value changes; comments, key order and quoting of everything else survive,
 * so a dropdown change is a one-line diff in the file.
 */

import { isScalar, parseDocument } from 'yaml';

import { setText, textNode } from './yaml-text';

/** `undefined` removes the field (an optional one left empty). */
export type CardValue = string | number | boolean | string[] | undefined;

/**
 * Set `field` to `value` in the block's source. A source that does not parse,
 * or a head field (`id`, `kind`), returns the source unchanged.
 */
export function applyCardEdit(source: string, field: string, value: CardValue): string {
  if (field === 'id' || field === 'kind') return source;
  const doc = parseDocument(source);
  if (doc.errors.length) return source;
  if (value === undefined) {
    doc.delete(field);
  } else {
    const node = doc.get(field, true);
    // A scalar keeps its node, so a trailing comment on its line stays put.
    if (isScalar(node) && typeof value === 'string') setText(node, value);
    else if (isScalar(node) && !Array.isArray(value)) node.value = value;
    else doc.set(field, doc.createNode(Array.isArray(value) ? value.map(textNode) : typeof value === 'string' ? textNode(value) : value));
  }
  return doc.toString({ flowCollectionPadding: false, lineWidth: 0 });
}

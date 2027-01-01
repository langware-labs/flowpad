/**
 * Text a card writes into its block's YAML.
 *
 * A block has two readers that disagree on what a bare word is: the app (YAML
 * 1.2) and `flow` (PyYAML, YAML 1.1). `Yes`, `2026-01-01` or `1:30` is text in
 * the app and a boolean, a date or a number in `flow`, which then refuses the
 * block. So text either one would misread is written in quotes. The Python twin
 * is `_Indented` in `flow_sdk/lw/blocks.py`; both are held to
 * `tests/fixtures/lw_text_contract.json`.
 */

import { Scalar, stringify } from 'yaml';

/** Never typed on purpose, and refused by one reader or the other: control characters and halves of a broken emoji. */
// eslint-disable-next-line no-control-regex
const INVISIBLE = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\ufeff]|[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g;

/** What `flow` reads differently although `yaml`'s own 1.1 rules do not quote it. */
const QUOTED = /[\t\u2028\u2029]|^(?:=|<<)$/;

/** Typed text as it is stored: one kind of line end, nothing invisible. */
export function cleanText(text: string): string {
  return text.replace(/\r\n?|\u0085/g, '\n').replace(INVISIBLE, '');
}

/**
 * Put `text` in `node`, written so both readers get it back exactly.
 *
 * Several lines are written as they were typed, one under the other (`|-`), not
 * folded into a quoted string; a sentence back on one line leaves the block form again.
 */
export function setText(node: Scalar, text: string): void {
  const value = cleanText(text);
  const wasBlock = node.type === Scalar.BLOCK_LITERAL || node.type === Scalar.BLOCK_FOLDED;
  node.value = value;
  if (QUOTED.test(value)) node.type = Scalar.QUOTE_DOUBLE;
  else if (value.includes('\n')) node.type = Scalar.BLOCK_LITERAL;
  else if (stringify(value, { compat: 'yaml-1.1', lineWidth: 0 }).startsWith('"')) node.type = Scalar.QUOTE_DOUBLE;
  else if (wasBlock) node.type = Scalar.PLAIN;
}

/** A new node holding `text`. */
export function textNode(text: string): Scalar {
  const node = new Scalar('');
  setText(node, text);
  return node;
}

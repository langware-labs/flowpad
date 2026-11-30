/**
 * Base direction for paragraphs and headings that carry no explicit `dir`.
 *
 * Same rule as the read-only markdown view (`lib/text-direction.ts`): the
 * script that owns more of the block's WORDS wins, the UI locale breaks ties,
 * and inline code does not vote. `dir="auto"` read only the first strong
 * character, so a Hebrew bullet opening with `Hub:` rendered LTR.
 *
 * Applied as node decorations — `toDOM` only runs when a node's markup
 * changes, so a dir baked there would go stale while typing. A doc change
 * recomputes only the blocks it touched; a locale change recomputes them all.
 * An explicit `dir` attr (a `<p dir>` wrapper) is left alone.
 */

import { $prose } from '@milkdown/utils';
import { Plugin, PluginKey, type Transaction } from '@milkdown/prose/state';
import { AttrStep } from '@milkdown/prose/transform';
import { Decoration, DecorationSet } from '@milkdown/prose/view';
import type { Node as PMNode } from '@milkdown/prose/model';

import { directionOfText, type TextDirection } from '@src/lib/text-direction';

const AUTO_DIR_TYPES: ReadonlySet<string> = new Set(['paragraph', 'heading']);

/** The block's prose text, without inline code. */
function proseText(block: PMNode): string {
  let out = '';
  block.descendants((child) => {
    if (child.isText && !child.marks.some((m) => m.type.name === 'inlineCode')) out += child.text;
    out += ' ';
    return true;
  });
  return out;
}

function localeDir(): TextDirection {
  return typeof document !== 'undefined' && document.documentElement.dir === 'rtl' ? 'rtl' : 'ltr';
}

function decorate(node: PMNode, pos: number, tiebreak: TextDirection): Decoration | null {
  // `auto` asks for the same: the direction of the block's words.
  if (!AUTO_DIR_TYPES.has(node.type.name) || (node.attrs.dir && node.attrs.dir !== 'auto')) return null;
  return Decoration.node(pos, pos + node.nodeSize, { dir: directionOfText(proseText(node), tiebreak) });
}

/** One decoration per auto-dir block in `[from, to]`. */
function decorateRange(doc: PMNode, from: number, to: number, tiebreak: TextDirection): Decoration[] {
  const decos: Decoration[] = [];
  doc.nodesBetween(from, to, (node, pos) => {
    if (!AUTO_DIR_TYPES.has(node.type.name)) return true;
    const deco = decorate(node, pos, tiebreak);
    if (deco) decos.push(deco);
    return false;
  });
  return decos;
}

interface AutoDirState {
  set: DecorationSet;
  tiebreak: TextDirection;
}

function build(doc: PMNode): AutoDirState {
  const tiebreak = localeDir();
  return { set: DecorationSet.create(doc, decorateRange(doc, 0, doc.content.size, tiebreak)), tiebreak };
}

/** The ranges of the new doc a transaction wrote into. */
function changedRanges(tr: Transaction): [number, number][] {
  const ranges: [number, number][] = [];
  tr.mapping.maps.forEach((map, i) => {
    const rest = tr.mapping.slice(i + 1);
    const step = tr.steps[i];
    // An attribute change (the direction buttons) moves nothing, so its step map names no range.
    if (step instanceof AttrStep) ranges.push([rest.map(step.pos, -1), rest.map(step.pos + 1, 1)]);
    map.forEach((_oldStart, _oldEnd, newStart, newEnd) => {
      ranges.push([rest.map(newStart, -1), rest.map(newEnd, 1)]);
    });
  });
  return ranges;
}

function apply(tr: Transaction, prev: AutoDirState): AutoDirState {
  if (localeDir() !== prev.tiebreak) return build(tr.doc);
  if (!tr.docChanged) return prev;
  const doc = tr.doc;
  let set = prev.set.map(tr.mapping, doc);
  for (const [start, end] of changedRanges(tr)) {
    const from = Math.max(0, start - 1);
    const to = Math.min(doc.content.size, end + 1);
    // A block the change reached is decorated afresh: drop what it had, including a mapped deco that no longer
    // spans a whole block, and decorate each block those decos or the range touch.
    const stale = set.find(from, to);
    // A copy: `remove` nulls the entries it finds inside a child block (a list item) in the array it is given.
    set = set.remove(stale.slice());
    const fresh = decorateRange(doc, from, to, prev.tiebreak);
    const covered = new Set(fresh.map((d) => d.from));
    for (const old of stale) {
      if (covered.has(old.from)) continue;
      const node = doc.nodeAt(old.from);
      const deco = node ? decorate(node, old.from, prev.tiebreak) : null;
      if (deco) {
        fresh.push(deco);
        covered.add(old.from);
      }
    }
    set = set.add(doc, fresh);
  }
  return { set, tiebreak: prev.tiebreak };
}

const autoDirKey = new PluginKey<AutoDirState>('bidi-auto-dir');

export const bidiAutoDirPlugin = $prose(
  () =>
    new Plugin<AutoDirState>({
      key: autoDirKey,
      state: {
        init: (_, state) => build(state.doc),
        apply,
      },
      props: {
        decorations: (state) => autoDirKey.getState(state)?.set,
      },
    }),
);

// `[[tag]]` in a doc's text: drawn as the tag, one piece to edit, and added by typing `#`.
import { Schema } from '@milkdown/prose/model';
import { EditorState, TextSelection } from '@milkdown/prose/state';
import type { EditorView } from '@milkdown/prose/view';
import { describe, expect, it } from 'vitest';
import {
  canAddTag,
  closeTagMenu,
  createTagMentionsPlugin,
  openTagMenu,
  pickTag,
  setTagNames,
  tagMentionsKey,
  wordsAt,
} from '@src/components/milkdown-editor/plugins/tag-mentions';
import { wikiHref, wikiNameOf } from '@src/components/milkdown-editor/source-text';

const schema = new Schema({
  nodes: {
    doc: { content: 'block+' },
    paragraph: { group: 'block', content: 'text*', toDOM: () => ['p', 0] },
    code: { group: 'block', content: 'text*', code: true, toDOM: () => ['pre', 0] },
    text: {},
  },
  marks: { link: { attrs: { href: {} }, toDOM: () => ['a', 0] } },
});

const TAGS = ['crm.lead', 'crm.lead.new_one', 'leads', 'sales.my_lead'];

/** A doc of one block; `[[name]]` or `[[name|words]]` in `text` is a link, `|` alone the caret. */
function open(text: string, block = 'paragraph') {
  const parts = text.split(/(\[\[[^\]]+\]\])/).filter(Boolean);
  let caret = -1;
  let at = 1;
  const nodes = parts.flatMap((part) => {
    const [, name, words = name] = /^\[\[([^\]|]+)(?:\|([^\]]+))?\]\]$/.exec(part) ?? [];
    if (!name && part.includes('|')) caret = at + part.indexOf('|');
    const shown = name ? words : part.replace('|', '');
    at += shown.length;
    return shown ? schema.text(shown, name ? [schema.mark('link', { href: wikiHref(name) })] : []) : [];
  });
  const doc = schema.node('doc', null, [schema.node(block, null, nodes)]);
  const view = {
    state: EditorState.create({ doc, plugins: [createTagMentionsPlugin()] }),
    dispatch(tr: EditorState['tr']) {
      this.state = this.state.apply(tr);
    },
  } as unknown as EditorView & { state: EditorState };
  if (caret > 0) view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, caret)));
  setTagNames(view, new Set(TAGS));
  const now = () => tagMentionsKey.getState(view.state)!;
  return {
    view,
    /** What the menu is open for: what is typed after the `#`, or the words the button was pressed on. */
    open: () => (now().place ? (now().place!.typed ?? { on: wordsAt(view.state) }) : null),
    select: (from: number, to = from) =>
      view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, from, to))),
    tags: () => now().mentions.map((m) => m.tag),
    type: (typed: string) => [...typed].forEach((c) => view.dispatch(view.state.tr.insertText(c))),
    remove: (from: number, to: number) => view.dispatch(view.state.tr.delete(from, to)),
    /** The text, with links as `[[…]]`. */
    text: () => {
      let out = '';
      view.state.doc.firstChild!.forEach((node) => {
        const name = wikiNameOf((node.marks[0]?.attrs.href as string | undefined) ?? '');
        out += !name ? node.text : name === node.text ? `[[${name}]]` : `[[${name}|${node.text}]]`;
      });
      return out;
    },
  };
}

describe('a link to a tag', () => {
  it('is drawn as its last part, or as the words the doc gives it; a link to anything else stays a link', () => {
    const { view, tags } = open('a [[crm.lead]] b [[crm.lead|the lead]] c [[My page]]');
    expect(tags()).toEqual(['crm.lead', 'crm.lead']);
    const shown = tagMentionsKey.getState(view.state)!.decorations.find().map(({ from, to }) => view.state.doc.textBetween(from, to));
    expect(shown).toEqual(['crm.', 'lead', 'the lead']);
  });

  it('is one piece: removing a part removes it, the caret steps over it, and text beside it is not part of it', () => {
    const cut = open('see [[crm.lead]][[crm.lead]] now');
    expect(cut.tags()).toHaveLength(2);
    cut.remove(20, 21);
    expect(cut.text()).toBe('see [[crm.lead]] now');

    const { view, type, text } = open('|see [[crm.lead]]');
    const move = (pos: number) => view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, pos)));
    move(8);
    expect(view.state.selection.head).toBe(13);
    move(12);
    expect(view.state.selection.head).toBe(5);
    move(8); // the browser puts it inside, the plugin moves it to the end
    type('!');
    expect(text()).toBe('see [[crm.lead]]!');
    view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, 5, 13)));
    type('no'); // over all of it
    expect(text()).toBe('see no!');
  });
});

describe('typing # and a letter', () => {
  it('opens the menu for the word, and the picked tag takes its place', () => {
    const { view, type, open: menu, text } = open('call |');
    type('#');
    expect(menu()).toBeNull();
    type('le');
    expect(menu()).toBe('le');
    pickTag(view, 'sales.my_lead');
    expect(menu()).toBeNull();
    type('.');
    expect(text()).toBe('call [[sales.my_lead]].');
    type(' #vi');
    pickTag(view, 'violin'); // just made
    type('!');
    expect(text()).toBe('call [[sales.my_lead]]. [[violin]]!');
  });

  it('stays closed for the word it was closed for, whatever is read meanwhile, and opens for the next', () => {
    const { view, type, open: menu } = open('|');
    type('#le');
    closeTagMenu(view);
    setTagNames(view, new Set(['leads']));
    type('a');
    expect(menu()).toBeNull();
    type(' #s');
    expect(menu()).toBe('s');
  });

  it.each([
    ['a number', '|', '#1le', 'paragraph'],
    ['the middle of a word', 'a|', '#le', 'paragraph'],
    ['a word that cannot be a tag', '|', '#שלום', 'paragraph'],
    ['a space after it', '|', '#le ', 'paragraph'],
    ['a code block', '|', '#le', 'code'],
  ])('opens nothing for %s', (_what, text, typed, block) => {
    const { type, open: menu } = open(text, block);
    type(typed);
    expect(menu()).toBeNull();
  });
});

describe('the button', () => {
  it('puts the tag at the caret, or on the words that are selected, which stay as they are', () => {
    const { view, open: menu, select, text } = open('ask the new customer now');
    select(1);
    openTagMenu(view);
    expect(menu()).toEqual({ on: '' });
    pickTag(view, 'leads');
    expect(text()).toBe('[[leads]]ask the new customer now');
    select(13, 27); // with the space after them
    openTagMenu(view);
    expect(menu()).toEqual({ on: 'new customer' });
    pickTag(view, 'crm.lead');
    expect(text()).toBe('[[leads]]ask the [[crm.lead|new customer]] now');
  });

  it.each([
    ['words that are its name', 'call leads now', 6, 11, 'leads', 'call [[leads]] now'],
    ['words that are its last part', 'call lead now', 6, 10, 'crm.lead', 'call [[crm.lead]] now'],
    ['a tag', 'call [[crm.lead]] now', 6, 14, 'leads', 'call [[leads]] now'],
    ['a tag with words', 'call [[crm.lead|her]] now', 6, 9, 'leads', 'call [[leads|her]] now'],
  ])('on %s', (_what, doc, from, to, tag, after) => {
    const { view, select, text } = open(doc);
    select(from, to);
    openTagMenu(view);
    pickTag(view, tag);
    expect(text()).toBe(after);
  });

  it('is off where a tag cannot be', () => {
    const link = open('a [[My page]] b [c]');
    link.select(5);
    expect(canAddTag(link.view.state)).toBe(false);
    link.select(1, 5);
    expect(canAddTag(link.view.state)).toBe(false);
    link.select(12, 16);
    expect(canAddTag(link.view.state)).toBe(false);
    link.select(1, 2);
    expect(canAddTag(link.view.state)).toBe(true);
    expect(canAddTag(open('|x', 'code').view.state)).toBe(false);
  });
});

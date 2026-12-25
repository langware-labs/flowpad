// `[[tag]]` in a doc's text: drawn as the tag, one piece to edit, and added by typing `#`.
import { Schema } from '@milkdown/prose/model';
import { EditorState, TextSelection } from '@milkdown/prose/state';
import type { EditorView } from '@milkdown/prose/view';
import { describe, expect, it } from 'vitest';
import {
  createTagMentionsPlugin,
  offeredTags,
  openTagList,
  pickTag,
  setTagNames,
  tagMentionsKey,
} from '@src/components/milkdown-editor/plugins/tag-mentions';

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
    return shown ? schema.text(shown, name ? [schema.mark('link', { href: `/dock/assets/wiki/${name}` })] : []) : [];
  });
  const doc = schema.node('doc', null, [schema.node(block, null, nodes)]);
  const view = {
    focus() {},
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
    offered: () => now().offer?.names ?? null,
    tags: () => now().mentions.map((m) => m.tag),
    type: (typed: string) => [...typed].forEach((c) => view.dispatch(view.state.tr.insertText(c))),
    remove: (from: number, to: number) => view.dispatch(view.state.tr.delete(from, to)),
    /** The text, with links as `[[…]]`. */
    text: () => {
      let out = '';
      view.state.doc.firstChild!.forEach((node) => (out += node.marks.length ? `[[${node.text}]]` : node.text));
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
  it('offers the tags whose last part starts with it first, and puts the picked one in the text', () => {
    const { view, type, offered, text } = open('call |');
    type('#');
    expect(offered()).toBeNull();
    type('le');
    expect(offered()).toEqual(['crm.lead', 'leads', 'crm.lead.new_one', 'sales.my_lead']);
    expect(offeredTags(TAGS, 'CRM.')).toEqual(['crm.lead', 'crm.lead.new_one']);
    pickTag(view, 'sales.my_lead');
    type('.');
    expect(text()).toBe('call [[sales.my_lead]].');
    expect(offered()).toBeNull();
  });

  it('ends with the pick, also when the button opened the list', () => {
    const { view, type, offered, text } = open('call |');
    openTagList(view);
    type('lead');
    expect(offered()).toContain('crm.lead');
    pickTag(view, 'crm.lead');
    expect(offered()).toBeNull();
    type('s');
    expect(offered()).toBeNull();
    expect(text()).toBe('call [[crm.lead]]s');
  });

  it.each([
    ['a number', '|', '#1le', 'paragraph'],
    ['the middle of a word', 'a|', '#le', 'paragraph'],
    ['a word no tag has', '|', '#zz', 'paragraph'],
    ['a space after it', '|', '#le ', 'paragraph'],
    ['a code block', '|', '#le', 'code'],
  ])('offers nothing for %s', (_what, text, typed, block) => {
    const { type, offered } = open(text, block);
    type(typed);
    expect(offered()).toBeNull();
  });
});

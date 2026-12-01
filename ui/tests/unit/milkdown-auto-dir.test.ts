/**
 * The editor gives each paragraph the direction most of its words have, like the read-only
 * markdown view — not `dir="auto"`, which let one leading English word (`Hub:`) flip a Hebrew
 * bullet to LTR.
 */
import { afterEach, describe, expect, it } from 'vitest';
import { Editor, defaultValueCtx, editorViewCtx, rootCtx } from '@milkdown/core';
import { commonmark } from '@milkdown/preset-commonmark';
import { bidiPlugins } from '@src/components/milkdown-editor/plugins/bidi';

let editor: Editor | null = null;
afterEach(async () => {
  await editor?.destroy();
  editor = null;
});

async function mount(markdown: string): Promise<HTMLElement> {
  const root = document.createElement('div');
  editor = await Editor.make()
    .config((ctx) => {
      ctx.set(rootCtx, root);
      ctx.set(defaultValueCtx, markdown);
    })
    .use(commonmark)
    .use(bidiPlugins)
    .create();
  return root;
}

describe('editor paragraph direction', () => {
  it('a Hebrew bullet that opens with an English word stays RTL', async () => {
    const root = await mount('- Hub: קוד אבטחה דורש אישור מפורש, בכל שינוי.\n- oss: data drivers\n');
    const [hebrew, english] = root.querySelectorAll('li > p');
    expect(hebrew.getAttribute('dir')).toBe('rtl');
    expect(english.getAttribute('dir')).toBe('ltr');
  });

  it('inline code does not vote', async () => {
    const root = await mount('נשמר דרך `flow_sdk schema data_spec register_builtin_kinds`\n');
    expect(root.querySelector('p')?.getAttribute('dir')).toBe('rtl');
  });

  it('an explicit dir wins', async () => {
    const root = await mount('<p dir="ltr">\n\nשלום עולם\n\n</p>\n');
    expect(root.querySelector('p')?.getAttribute('dir')).toBe('ltr');
  });

  it('a direction set on a paragraph shows at once, and Auto hands it back to its words', async () => {
    const root = await mount('שלום לכולם\n');
    const view = editor!.ctx.get(editorViewCtx);
    const set = (dir: string | null) => view.dispatch(view.state.tr.setNodeAttribute(0, 'dir', dir));
    const shown = () => root.querySelector('p')?.getAttribute('dir');

    set('ltr');
    expect(shown()).toBe('ltr');
    set('auto');
    expect(shown()).toBe('rtl');
    set('ltr');
    set(null);
    expect(shown()).toBe('rtl');
  });

  it('typing turns only the paragraph it changes', async () => {
    const root = await mount('hello\n\nworld\n');
    const view = editor!.ctx.get(editorViewCtx);
    view.dispatch(view.state.tr.insertText(' שלום עולם יפה מאוד', 6)); // the end of "hello"
    const [first, second] = root.querySelectorAll('p');
    expect(first.getAttribute('dir')).toBe('rtl');
    expect(second.getAttribute('dir')).toBe('ltr');
  });
});

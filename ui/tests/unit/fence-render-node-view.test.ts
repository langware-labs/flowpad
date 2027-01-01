/**
 * The `code_block` NodeView, mounted on a real `EditorView` in jsdom.
 *
 * Uses a stub renderer rather than mermaid — what's under test is the view
 * contract (fallback, tab strip, error handling, cleanup), not diagram output.
 */

import { createFenceModePlugin } from '@src/components/milkdown-editor/plugins/fence-render/fence-mode';
import { createFenceNodeViewConstructor, fenceNodeViewConstructor } from '@src/components/milkdown-editor/plugins/fence-render/node-view';
import { NO_HOST_SERVICES, type FenceHostServices } from '@src/components/milkdown-editor/plugins/fence-render/host-services';
import {
  clearFenceRenderers,
  registerFenceRenderer,
  type FenceRenderContext,
} from '@src/components/milkdown-editor/plugins/fence-render/registry';
import { history, undo } from '@milkdown/prose/history';
import { Schema, type Node as PMNode } from '@milkdown/prose/model';
import { EditorState, TextSelection } from '@milkdown/prose/state';
import { EditorView } from '@milkdown/prose/view';
import { afterEach, describe, expect, it, vi } from 'vitest';

const schema = new Schema({
  nodes: {
    doc: { content: 'block+' },
    paragraph: { content: 'text*', group: 'block', toDOM: () => ['p', 0] },
    code_block: {
      content: 'text*',
      group: 'block',
      code: true,
      marks: '',
      attrs: { language: { default: '' } },
      toDOM: (node) => ['pre', { 'data-language': node.attrs.language }, ['code', 0]],
    },
    text: { inline: true },
  },
});

function fence(language: string, code: string): PMNode {
  return schema.nodes.code_block.create({ language }, schema.text(code));
}

/**
 * Docs under test start with a paragraph on purpose. ProseMirror puts the
 * initial selection at the first valid text position, so a doc whose first
 * node is the fence would open with the caret *inside* it — caret precedence
 * would then correctly force the code tab, and any assertion about the default
 * render tab would be testing the fixture rather than the feature.
 */
function para(text: string): PMNode {
  return schema.nodes.paragraph.create(null, schema.text(text));
}

let view: EditorView | null = null;

function mount(...content: PMNode[]): EditorView {
  return mountWith(NO_HOST_SERVICES, ...content);
}

function mountWith(host: FenceHostServices, ...content: PMNode[]): EditorView {
  const place = document.createElement('div');
  document.body.appendChild(place);
  view = new EditorView(place, {
    state: EditorState.create({
      doc: schema.nodes.doc.create(null, content),
      plugins: [createFenceModePlugin()],
    }),
    nodeViews: { code_block: createFenceNodeViewConstructor(() => host) },
  });
  return view;
}

/** Let the NodeView's initial render (scheduled at delay 0) settle. */
async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 20));
}

function block(view: EditorView): HTMLElement | null {
  return view.dom.querySelector('[data-testid="fence-render-block"]');
}

afterEach(() => {
  view?.destroy();
  view = null;
  document.body.innerHTML = '';
  clearFenceRenderers();
});

describe('fence NodeView fallback', () => {
  /*
   * The single most important behaviour: a language with no renderer must come
   * out exactly as it did before this plugin existed, or every ordinary code
   * fence in the app regresses.
   */
  it('renders an unregistered language as a plain pre > code', async () => {
    const v = mount(fence('python', 'x = 1'));
    await settle();

    expect(block(v)).toBeNull();
    const pre = v.dom.querySelector('pre');
    expect(pre).not.toBeNull();
    expect(pre?.querySelector('code')?.textContent).toBe('x = 1');
    expect(pre?.getAttribute('data-language')).toBe('python');
    expect(v.dom.querySelector('.fence-render-tabs')).toBeNull();
  });

  it('renders a bare fence with no info string as a plain pre > code', async () => {
    const v = mount(fence('', 'plain'));
    await settle();
    expect(block(v)).toBeNull();
    expect(v.dom.querySelector('pre code')?.textContent).toBe('plain');
  });
});

describe('fence NodeView with a renderer', () => {
  function stubRenderer(impl?: (code: string, host: HTMLElement) => void | Promise<void>) {
    const render = vi.fn(
      impl ??
        ((code: string, host: HTMLElement) => {
          host.textContent = `rendered:${code}`;
        }),
    );
    registerFenceRenderer({ language: 'stub', tabLabel: 'Preview', render });
    return render;
  }

  it('builds the tab strip, preview and source, starting on the render tab', async () => {
    stubRenderer();
    const v = mount(para('intro'), fence('stub', 'hello'));
    await settle();

    const el = block(v);
    expect(el).not.toBeNull();
    expect(el?.dataset.mode).toBe('render');

    const tabs = [...el!.querySelectorAll('.fence-render-tab')].map((t) => t.textContent);
    expect(tabs).toEqual(['Preview', 'Code']);

    const preview = el!.querySelector('.fence-render-preview') as HTMLElement;
    const source = el!.querySelector('.fence-render-source') as HTMLElement;
    expect(preview.hidden).toBe(false);
    expect(source.hidden).toBe(true);
    expect(preview.textContent).toContain('rendered:hello');
    // contentDOM must exist even while hidden — ProseMirror maps positions through it.
    expect(source.querySelector('code')?.textContent).toBe('hello');
  });

  it('keeps Code as the editable ProseMirror source in an editable host', async () => {
    stubRenderer();
    const v = mount(para('intro'), fence('stub', 'hello'));
    await settle();

    const fencePos = v.state.doc.firstChild!.nodeSize;
    v.dispatch(v.state.tr.setSelection(TextSelection.create(v.state.doc, fencePos + 1)));
    v.dispatch(v.state.tr.insertText('Y', fencePos + 1));

    const source = block(v)!.querySelector('.fence-render-source') as HTMLElement;
    expect(v.dom.getAttribute('contenteditable')).toBe('true');
    expect(source.hidden).toBe(false);
    expect(source.querySelector('code')?.textContent).toBe('Yhello');
    expect(v.state.doc.nodeAt(fencePos)?.textContent).toBe('Yhello');
  });

  it('passes the source text and a block id to the renderer', async () => {
    const render = stubRenderer();
    mount(fence('stub', 'graph TD;'));
    await settle();

    expect(render).toHaveBeenCalledOnce();
    const [code, host, ctx] = render.mock.calls[0];
    expect(code).toBe('graph TD;');
    expect(host).toBeInstanceOf(HTMLElement);
    expect(ctx.blockId).toMatch(/^fence-render-\d+$/);
    expect(typeof ctx.commit).toBe('function');
    expect(['light', 'dark']).toContain(ctx.theme);
  });

  it('gives each block a distinct id', async () => {
    const render = stubRenderer();
    mount(fence('stub', 'a'), fence('stub', 'b'));
    await settle();

    const ids = render.mock.calls.map((call) => call[2].blockId);
    expect(new Set(ids).size).toBe(2);
  });

  it('switches to the code tab when the caret enters the block', async () => {
    stubRenderer();
    const v = mount(para('intro'), fence('stub', 'hello'));
    await settle();
    expect(block(v)!.dataset.mode).toBe('render');

    const fencePos = v.state.doc.firstChild!.nodeSize;
    v.dispatch(v.state.tr.setSelection(TextSelection.create(v.state.doc, fencePos + 1)));
    await settle();

    const el = block(v)!;
    expect(el.dataset.mode).toBe('code');
    expect((el.querySelector('.fence-render-source') as HTMLElement).hidden).toBe(false);
    expect((el.querySelector('.fence-render-preview') as HTMLElement).hidden).toBe(true);
    expect(el.querySelector('[data-testid="fence-render-tab-code"]')?.getAttribute('aria-selected')).toBe('true');
  });

  /*
   * A half-typed block must degrade to "stale output + error", never flash to
   * blank — that is the whole reason the renderer contract is throw-based.
   */
  it('keeps the last good output and shows an error chip when a render throws', async () => {
    let shouldFail = false;
    stubRenderer((code, host) => {
      if (shouldFail) throw new Error('Parse error on line 2');
      host.textContent = `rendered:${code}`;
    });

    const v = mount(fence('stub', 'good'));
    await settle();
    expect(block(v)!.textContent).toContain('rendered:good');

    shouldFail = true;
    v.dispatch(v.state.tr.insertText(' broken', 5));
    await new Promise((resolve) => setTimeout(resolve, 250)); // past the render debounce

    const el = block(v)!;
    const feedback = el.querySelector('.fence-render-feedback') as HTMLElement;
    expect(el.dataset.mode).toBe('code');
    expect(feedback.hidden).toBe(false);
    expect(feedback.querySelector('[data-testid="fence-render-error"]')?.textContent).toBe('Parse error on line 2');
    expect(el.querySelector('.fence-render-preview')?.textContent).toContain('rendered:good');
  });

  it('recovers once the source is valid again', async () => {
    let shouldFail = true;
    stubRenderer((code, host) => {
      if (shouldFail) throw new Error('nope');
      host.textContent = `rendered:${code}`;
    });

    const v = mount(fence('stub', 'bad'));
    await settle();
    expect(block(v)!.querySelector('[data-testid="fence-render-error"]')).not.toBeNull();

    shouldFail = false;
    v.dispatch(v.state.tr.insertText('!', 4));
    await new Promise((resolve) => setTimeout(resolve, 250));

    const el = block(v)!;
    expect(el.querySelector('.fence-render-preview')?.textContent).toContain('rendered:bad!');
    expect(el.querySelector('[data-testid="fence-render-error"]')).toBeNull();
  });

  /*
   * Regression: `renderedCode` holds the last SUCCESSFUL text, so editing a
   * good block to a bad one and back lands on text that already equals it.
   * Without a failed-attempt flag the re-render is skipped as a no-op and the
   * error chip is stranded on a block whose source is valid again.
   */
  it('clears the error when the source is edited back to its original text', async () => {
    let shouldFail = false;
    stubRenderer((code, host) => {
      if (shouldFail) throw new Error('boom');
      host.textContent = `rendered:${code}`;
    });

    const v = mount(para('intro'), fence('stub', 'good'));
    await settle();
    const fencePos = v.state.doc.firstChild!.nodeSize;

    // Break it.
    shouldFail = true;
    v.dispatch(v.state.tr.insertText('X', fencePos + 5));
    await new Promise((resolve) => setTimeout(resolve, 250));
    expect(block(v)!.querySelector('[data-testid="fence-render-error"]')).not.toBeNull();

    // Undo the edit: the text is now identical to the last good render.
    shouldFail = false;
    v.dispatch(v.state.tr.delete(fencePos + 5, fencePos + 6));
    await new Promise((resolve) => setTimeout(resolve, 250));

    const el = block(v)!;
    expect(el.querySelector('[data-testid="fence-render-error"]')).toBeNull();
    expect(el.querySelector('.fence-render-preview')?.textContent).toContain('rendered:good');
  });

  describe('commit', () => {
    /** A renderer that commits `next` the first time it is asked to render. */
    function committingRenderer(next: string) {
      registerFenceRenderer({
        language: 'stub',
        tabLabel: 'Preview',
        render: (code, host, ctx) => {
          host.textContent = `rendered:${code}`;
          if (code !== next) ctx.commit(next, code);
        },
      });
    }

    it('writes the new source into the document', async () => {
      committingRenderer('after');
      const v = mount(para('intro'), fence('stub', 'before'));
      await settle();

      const fencePos = v.state.doc.firstChild!.nodeSize;
      expect(v.state.doc.nodeAt(fencePos)!.textContent).toBe('after');
    });

    /*
     * A fence body never carries a trailing newline — the markdown serializer
     * emits the one before the closing ```. A renderer built on a real
     * serializer (`yaml`'s `toString()` always ends with \n) would otherwise
     * add a blank line inside the block on every commit.
     */
    it('strips a trailing newline from the committed source', async () => {
      committingRenderer('a: 1\nb: 2\n');
      const v = mount(para('intro'), fence('stub', 'a: 1'));
      await settle();

      const fencePos = v.state.doc.firstChild!.nodeSize;
      expect(v.state.doc.nodeAt(fencePos)!.textContent).toBe('a: 1\nb: 2');
    });

    /*
     * The render pane sits outside ProseMirror's editable check, so a renderer
     * could otherwise write to a document the user is only reading.
     */
    it('refuses to write when the host is read-only', async () => {
      committingRenderer('after');
      const place = document.createElement('div');
      document.body.appendChild(place);
      view = new EditorView(place, {
        state: EditorState.create({
          doc: schema.nodes.doc.create(null, [para('intro'), fence('stub', 'before')]),
          plugins: [createFenceModePlugin()],
        }),
        nodeViews: { code_block: fenceNodeViewConstructor },
        editable: () => false,
      });
      await settle();

      const fencePos = view.state.doc.firstChild!.nodeSize;
      expect(view.state.doc.nodeAt(fencePos)!.textContent).toBe('before');
      expect(view.dom.getAttribute('contenteditable')).toBe('false');
    });

    it('tells the renderer whether the host is editable', async () => {
      const render = vi.fn((code: string, host: HTMLElement) => {
        host.textContent = code;
      });
      registerFenceRenderer({ language: 'stub', tabLabel: 'Preview', render });

      const place = document.createElement('div');
      document.body.appendChild(place);
      view = new EditorView(place, {
        state: EditorState.create({
          doc: schema.nodes.doc.create(null, [para('intro'), fence('stub', 'x')]),
          plugins: [createFenceModePlugin()],
        }),
        nodeViews: { code_block: fenceNodeViewConstructor },
        editable: () => false,
      });
      await settle();

      expect(render.mock.calls[0][2].editable).toBe(false);
    });

    it('makes each edit its own undo step, and draws an undone one at once', async () => {
      let commit!: FenceRenderContext['commit'];
      registerFenceRenderer({
        language: 'stub',
        tabLabel: 'Preview',
        render: (code, host, ctx) => {
          host.textContent = `rendered:${code}`;
          commit = ctx.commit;
        },
      });
      const v = mount(para('intro'), fence('stub', 'zero'));
      v.updateState(v.state.reconfigure({ plugins: [...v.state.plugins, history()] }));
      await settle();
      const source = () => v.state.doc.lastChild!.textContent;

      // Two quick edits: the history would group them into one step.
      commit('one', 'zero');
      commit('two', 'one');
      undo(v.state, v.dispatch);
      expect(source()).toBe('one');
      await settle();
      expect(block(v)!.querySelector('.fence-render-preview')!.textContent).toBe('rendered:one');
      undo(v.state, v.dispatch);
      expect(source()).toBe('zero');
    });

    /*
     * The host suppresses the re-render its own commit triggers, so a renderer
     * can keep interactive DOM (and the user's focus in it) alive across a
     * write. Without this the field would be torn down mid-edit.
     */
    it('does not re-render the block in response to its own commit', async () => {
      const render = vi.fn((code: string, host: HTMLElement, ctx: FenceRenderContext) => {
        host.textContent = `rendered:${code}`;
        if (code === 'before') ctx.commit('after', code);
      });
      registerFenceRenderer({ language: 'stub', tabLabel: 'Preview', render });

      mount(para('intro'), fence('stub', 'before'));
      await new Promise((resolve) => setTimeout(resolve, 300));

      expect(render).toHaveBeenCalledOnce();
    });
  });

  it('re-renders when the source changes', async () => {
    const render = stubRenderer();
    const v = mount(fence('stub', 'one'));
    await settle();

    v.dispatch(v.state.tr.insertText('!', 4));
    await new Promise((resolve) => setTimeout(resolve, 250));

    expect(render).toHaveBeenCalledTimes(2);
    expect(render.mock.calls[1][0]).toBe('one!');
  });

  it('rebuilds the view when the info string changes to an unregistered language', async () => {
    stubRenderer();
    const v = mount(fence('stub', 'hello'));
    await settle();
    expect(block(v)).not.toBeNull();

    v.dispatch(v.state.tr.setNodeMarkup(0, undefined, { language: 'python' }));
    await settle();

    expect(block(v)).toBeNull();
    expect(v.dom.querySelector('pre code')?.textContent).toBe('hello');
  });
});

describe('a renderer with extra views and a tag', () => {
  const tab = (view: EditorView, id: string) =>
    block(view)!.querySelector<HTMLButtonElement>(`[data-testid="fence-render-tab-${id}"]`);
  const press = (button: HTMLButtonElement) => button.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));

  /** A block whose source lists its extra views, one word each; each view draws its own name. */
  function register() {
    registerFenceRenderer({
      language: 'stub',
      tabLabel: 'Stub',
      render: (code, host, ctx) => {
        host.textContent = `${ctx.view ?? 'main'}: ${code}`;
      },
      chrome: (code) => ({
        tag: 'docs.stub.block',
        views: code.split(' ').filter((word) => word !== '-').map((id, n) => ({ id, label: id, count: n + 1, tone: 'warn' as const })),
      }),
    });
  }

  it('leads the row with the tag, then a tab per view with its counter before Code, then the block actions', async () => {
    register();
    const v = mount(para('x'), fence('stub', 'issues references'));
    await settle();
    const row = [...block(v)!.querySelector('.fence-render-tabs')!.children].map((node) => node.className);
    expect(row[0]).toBe('fence-render-tag');
    expect(row.at(-1)).toBe('fence-render-actions');
    const tabs = [...block(v)!.querySelectorAll('.fence-render-tabs > button')].map((node) => node.textContent);
    expect(tabs).toEqual(['Stub', 'issues1', 'references2', 'Code']);
    expect(block(v)!.querySelector('[data-testid="fence-render-tag"]')!.getAttribute('title')).toBe('docs.stub.block');
  });

  it('opens the tag browser from the chip, and changes the tag from its pencil while editing', async () => {
    const render = vi.fn((code: string, host: HTMLElement) => void (host.textContent = code));
    registerFenceRenderer({
      language: 'stub',
      tabLabel: 'Stub',
      render,
      chrome: (code) => ({ tag: code }),
      retag: (_code, tag) => tag,
    });
    const pickTag = vi.fn<NonNullable<FenceHostServices['pickTag']>>();
    const openTag = vi.fn();
    const open = async (editable: boolean, host: Partial<FenceHostServices> = { openTag, pickTag }) => {
      view?.destroy();
      view = new EditorView(document.body.appendChild(document.createElement('div')), {
        state: EditorState.create({
          doc: schema.nodes.doc.create(null, [para('x'), fence('stub', 'docs.old')]),
          plugins: [createFenceModePlugin()],
        }),
        nodeViews: { code_block: createFenceNodeViewConstructor(() => ({ ...NO_HOST_SERVICES, ...host })) },
        editable: () => editable,
      });
      await settle();
      return view;
    };
    const part = (id: string) => block(view!)!.querySelector<HTMLElement>(`[data-testid="fence-render-${id}"]`);

    // The hub has no tags to open or list: the chip is only a label.
    await open(true, {});
    expect(part('tag')!.tagName).toBe('SPAN');
    expect(part('retag')).toBeNull();

    await open(false);
    part('tag')!.click();
    expect(openTag).toHaveBeenLastCalledWith('docs.old');
    expect(part('retag')).toBeNull();

    const v = await open(true);
    part('tag')!.click();
    expect(openTag).toHaveBeenCalledTimes(2);
    expect(pickTag).not.toHaveBeenCalled();
    // The pencil is inside the tag, after its name.
    expect(part('tag')!.closest('.tag-pill')!.lastElementChild).toBe(part('retag'));
    part('retag')!.click();
    expect(pickTag).toHaveBeenCalledWith(part('retag'), 'docs.old', expect.any(Function));

    pickTag.mock.calls[0][2]('docs.new');
    await settle();
    expect(v.state.doc.lastChild!.textContent).toBe('docs.new');
    expect(part('tag')!.getAttribute('title')).toBe('docs.new');
    // What a link to a tag lands on follows the tag.
    expect(block(v)!.dataset.blockTag).toBe('docs.new');
    // The card keeps its own copy of the source: a stale one would write the old tag back.
    expect(render.mock.calls.at(-1)![0]).toBe('docs.new');
  });

  it('refuses a write made from text the block no longer holds, and draws the card again', async () => {
    let edit: FenceRenderContext['commit'] = () => false;
    const render = vi.fn((_code: string, _host: HTMLElement, ctx: FenceRenderContext) => void (edit = ctx.commit));
    registerFenceRenderer({ language: 'stub', tabLabel: 'Stub', render });
    const v = mount(para('x'), fence('stub', 'old'));
    await settle();
    // The file was rewritten on disk; the card on screen is still the old one.
    const at = v.state.doc.child(0).nodeSize + 1;
    v.dispatch(v.state.tr.insertText('newer', at, at + 3));

    expect(edit('old, edited', 'old')).toBe(false);
    expect(v.state.doc.lastChild!.textContent).toBe('newer');
    await settle();
    expect(render.mock.calls.at(-1)![0]).toBe('newer');
    expect(edit('newer, edited\n', 'newer\n')).toBe(true);
    expect(v.state.doc.lastChild!.textContent).toBe('newer, edited');
  });

  const order = (v: EditorView) => {
    const out: string[] = [];
    v.state.doc.forEach((n) => out.push(n.type.name));
    return out;
  };
  const act = (v: EditorView, id: string) =>
    (block(v)!.querySelector(`[data-testid="${id}"]`) as HTMLButtonElement).click();

  it('moves the block past its neighbour, and not past the edge', async () => {
    register();
    const v = mount(para('x'), fence('stub', 'issues references'), para('y'));
    await settle();
    act(v, 'fence-render-move-down');
    act(v, 'fence-render-move-down');
    expect(order(v)).toEqual(['paragraph', 'paragraph', 'code_block']);
    act(v, 'fence-render-move-up');
    act(v, 'fence-render-move-up');
    expect(order(v)).toEqual(['code_block', 'paragraph', 'paragraph']);
  });

  it('deletes the block only after the inline confirm', async () => {
    register();
    const v = mount(para('x'), fence('stub', 'issues references'));
    await settle();
    act(v, 'fence-render-delete');
    act(v, 'fence-render-delete-no');
    expect(order(v)).toHaveLength(2);
    act(v, 'fence-render-delete');
    act(v, 'fence-render-delete-yes');
    expect(order(v)).toEqual(['paragraph']);
  });

  it('shows a view when its tab is pressed, and the main one again from its own tab', async () => {
    register();
    const v = mount(para('x'), fence('stub', 'issues references'));
    await settle();
    press(tab(v, 'issues')!);
    await settle();
    expect(block(v)!.querySelector('.fence-render-output')!.textContent).toBe('issues: issues references');
    expect(tab(v, 'issues')!.getAttribute('aria-selected')).toBe('true');
    expect(tab(v, 'render')!.getAttribute('aria-selected')).toBe('false');
    press(tab(v, 'render')!);
    await settle();
    expect(block(v)!.querySelector('.fence-render-output')!.textContent).toBe('main: issues references');
  });

  it('redraws the row after an edit the card makes itself', async () => {
    let commit: (next: string) => void = () => {};
    registerFenceRenderer({
      language: 'stub',
      tabLabel: 'Stub',
      render: (code, _host, ctx) => {
        commit = (next) => void ctx.commit(next, code);
      },
      chrome: (code) => ({ views: code.split(' ').map((id) => ({ id, label: id })) }),
    });
    const v = mount(para('x'), fence('stub', 'issues references'));
    await settle();
    commit('issues');
    expect(tab(v, 'references')).toBeNull();
    expect(tab(v, 'issues')).not.toBeNull();
  });

  it('tells the card when the blocks of the project were read anew, until the block is gone', async () => {
    const watchers = new Set<() => void>();
    const redraw = vi.fn();
    registerFenceRenderer({ language: 'stub', tabLabel: 'Stub', render: (_code, _host, ctx) => ctx.onBlocksChange?.(redraw) });
    const blocks = {
      index: () => undefined,
      open: () => {},
      pick: () => {},
      watch: (listener: () => void) => (watchers.add(listener), () => void watchers.delete(listener)),
    };
    const v = mountWith({ ...NO_HOST_SERVICES, blocks }, para('x'), fence('stub', 'a'));
    await settle();
    watchers.forEach((listener) => listener());
    expect(redraw).toHaveBeenCalledOnce();
    v.destroy();
    expect(watchers.size).toBe(0);
  });

  it('falls back to the main view when the view on screen goes away', async () => {
    register();
    const v = mount(para('x'), fence('stub', 'issues'));
    await settle();
    press(tab(v, 'issues')!);
    await settle();
    const pos = 3; // after the paragraph
    v.dispatch(v.state.tr.replaceWith(pos + 1, pos + 1 + 'issues'.length, schema.text('-')));
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(tab(v, 'issues')).toBeNull();
    expect(block(v)!.querySelector('.fence-render-output')!.textContent).toBe('main: -');
    expect(tab(v, 'render')!.getAttribute('aria-selected')).toBe('true');
  });
});

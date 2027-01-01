/**
 * Opening a document in the editor must not change it. The agent page's Instructions editor
 * emitted a re-serialized body on mount (the `trailing` plugin's empty paragraph = one more
 * newline), so the draft was dirty before anyone typed and the next save of any field rewrote
 * system_prompt.md and git auto-committed it ("Flowpad: <agent> vN" per page visit).
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { useCallback, useState } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Editor, defaultValueCtx, editorViewCtx, remarkStringifyOptionsCtx, rootCtx, serializerCtx } from '@milkdown/core';
import { commonmark } from '@milkdown/preset-commonmark';
import { gfm } from '@milkdown/preset-gfm';
import { MilkdownEditor } from '@src/components/milkdown-editor/MilkdownEditor';
import { sourceBullet, tightLists } from '@src/components/milkdown-editor/plugins/list-spread';

const PROMPT = readFileSync(join(__dirname, 'fixtures/procurement-system-prompt.md'), 'utf8');

afterEach(cleanup);

async function roundTrip(markdown: string): Promise<string> {
  const editor = await Editor.make()
    .config((ctx) => {
      ctx.set(rootCtx, document.createElement('div'));
      ctx.set(defaultValueCtx, markdown);
      ctx.update(remarkStringifyOptionsCtx, (prev) => tightLists(prev, sourceBullet(markdown)));
    })
    .use(commonmark)
    .use(gfm)
    .create();
  const out = editor.action((ctx) => ctx.get(serializerCtx)(ctx.get(editorViewCtx).state.doc));
  await editor.destroy();
  return out;
}

describe('opening a document in the editor', () => {
  it('emits no change for the real procurement system_prompt.md', async () => {
    const onChange = vi.fn();
    render(<MemoryRouter><MilkdownEditor content={PROMPT} onChange={onChange} editorMode="editor" /></MemoryRouter>);
    // The editor initialises asynchronously; give it time to emit whatever it would.
    await new Promise((r) => setTimeout(r, 1000));
    expect(onChange).not.toHaveBeenCalled();
  });

  it.each([['closed at once', 0], ['left open', 300]])('emits no change when %s unedited, however the file spells its markdown', async (_, open) => {
    const onChange = vi.fn();
    const odd = '* one\n* two\n\n__bold__ and _it_\n\nSetext\n======\n\n| a|b |\n|-|-|\n| 1 | 2|\n';
    const { container, unmount } = render(<MemoryRouter><MilkdownEditor content={odd} onChange={onChange} editorMode="editor" /></MemoryRouter>);
    await waitFor(() => expect(container.querySelector('.ProseMirror')?.textContent).toContain('Setext'));
    await new Promise((r) => setTimeout(r, open)); // the listener reports 200 ms late
    unmount();
    expect(onChange).not.toHaveBeenCalled();
  });

  it('takes its own edit back without redrawing, when the file spells a link its own way', async () => {
    const editorRef = { current: null as Editor | null };
    const client = new QueryClient();
    let saved = 'See [[my_page]]\n';
    function Host() {
      const [content, setContent] = useState(saved);
      const onChange = useCallback((markdown: string) => setContent((saved = markdown)), []);
      return <MilkdownEditor content={content} onChange={onChange} editorRef={editorRef} editorMode="editor" />;
    }
    const { container } = render(<QueryClientProvider client={client}><MemoryRouter><Host /></MemoryRouter></QueryClientProvider>);
    await waitFor(() => expect(container.querySelector('.ProseMirror')?.textContent).toContain('my_page'));
    const view = editorRef.current!.action((ctx) => ctx.get(editorViewCtx));
    view.dispatch(view.state.tr.insertText('Now ', 1));
    const { doc } = view.state;
    await waitFor(() => expect(saved).toBe('Now See [[my_page]]\n'));
    expect(view.state.doc).toBe(doc);
  });

  it('leaves a block on the tab it shows when the file is rewritten under it', async () => {
    const doc = (issue: string) => `# Tags\n\n\`\`\`statements\ntag: a.b\nstatements:\n  - text: x\n    issues: [${issue}]\n\`\`\`\n`;
    const editor = (issue: string) => (
      <QueryClientProvider client={client}><MemoryRouter><MilkdownEditor content={doc(issue)} editorMode="editor" /></MemoryRouter></QueryClientProvider>
    );
    const client = new QueryClient();
    const { container, rerender } = render(editor('Old one.'));
    const tab = () => container.querySelector('[data-testid="fence-render-tab-issues"]');
    await waitFor(() => expect(tab()).not.toBeNull());
    fireEvent.mouseDown(tab()!);
    await waitFor(() => expect(container.textContent).toContain('Old one.'));
    rerender(editor('New one.'));
    await waitFor(() => expect(container.querySelector('.lw-card-issue')?.textContent).toBe('New one.'));
    expect(container.querySelector<HTMLElement>('.fence-render-block')!.dataset.mode).toBe('render');
    expect(tab()!.getAttribute('aria-selected')).toBe('true');
  });

  it('serializes the real system_prompt.md back to itself', async () => {
    expect(await roundTrip(PROMPT)).toBe(PROMPT);
  });

  it('keeps a `*` bullet source on `*` bullets', async () => {
    const star = '## Limits\n\n* One.\n* Two.\n';
    expect(await roundTrip(star)).toBe(star);
  });

  it('reads the bullet from list items, not fences or rules', () => {
    expect(sourceBullet('```\n* code\n```\n\n- real\n')).toBe('-');
    expect(sourceBullet('* * *\n\n+ item\n')).toBe('+');
    expect(sourceBullet('No lists.\n')).toBe('-');
  });
});

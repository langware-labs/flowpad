/**
 * The .pptx editor's wiring (jsdom, no backend, no layout engine). What it shares with the .docx
 * editor is tested there; the comments themselves in `unit/pptx-comments.test.ts`.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FSRef } from '@sdk';
import { blobBytes } from '../utils/blob-bytes';

const h = vi.hoisted(() => ({
  surface: null as null | { onEdit: () => void; onComment: () => void },
  exported: null as Uint8Array | null,
  revision: 0,
  hasCharts: false,
  legacy: false,
  readOnly: false,
  comment: vi.fn(),
}));

vi.mock('@src/components/assets/editor/pptx/pptx-runtime', async () => {
  const { useEffect } = await import('react');
  const thread = (id: string, slide: number) => ({
    ...{ id, slide, author: 'Dana', date: null, text: `On ${id}`, resolved: false, replies: [], quote: '' },
    cannotResolve: h.legacy,
  });
  const command =
    (name: string) =>
    (_editor: unknown, ...args: unknown[]): unknown =>
      h.comment(name, ...args.map((arg) => (arg as { id?: string }).id ?? arg));
  return {
    readReview: () => ({ threads: [thread('a', 0), thread('b', 0), thread('c', 2)], hasCharts: h.hasCharts }),
    startDraft: () => ({ slide: 1, slideId: '257', quote: 'ten days' }),
    addComment: command('add'),
    replyToComment: command('reply'),
    resolveComment: command('resolve'),
    deleteComment: command('delete'),
    showThread: command('show'),
    refusalMessage: ({ reason }: { reason: string }) => `refused: ${reason}`,
    PptxSurface: (props: NonNullable<typeof h.surface> & { onEditor: (e: unknown) => void }) => {
      h.surface = props;
      const { onEditor } = props;
      useEffect(() => {
        onEditor({
          editor: {},
          save: () => (h.exported ? Promise.resolve(h.exported) : Promise.reject(new Error('damaged slide'))),
          getDocumentHandle: () => ({ loadId: 'a', revision: h.revision }),
        });
        return () => onEditor(null);
      }, [onEditor]);
      return <div data-testid="surface" />;
    },
  };
});
vi.mock('@sdk/react/hooks', async (original) => ({ ...(await original<object>()), useFileWatch: () => {} }));
vi.mock('@src/hooks/useAuth', () => ({ useAuth: () => ({ currentUser: { name: 'Noa' } }) }));
vi.mock('@src/components/assets/editor/read-only', () => ({ useAssetReadOnly: () => h.readOnly }));
vi.mock('@src/components/assets/editor/AssetEditorHeader', () => ({
  AssetEditorHeader: ({ actions }: { actions?: React.ReactNode }) => <div>{actions}</div>,
}));

import { PptxAssetEditor } from '@src/components/assets/editor/pptx/PptxAssetEditor';

let files = 0;
async function open() {
  const written: number[][] = [];
  const fsRef = {
    path: '/p/docs/a.pptx',
    vpath: `compute_node-1/p/docs/${++files}.pptx`,
    readBlob: () => Promise.resolve({ arrayBuffer: () => Promise.resolve(new Uint8Array([1]).buffer) }),
    writeBlob: async (blob: Blob) => void written.push([...new Uint8Array(await blobBytes(blob))]),
  } as unknown as FSRef;
  render(<PptxAssetEditor fsRef={fsRef} reloadKey={1} />);
  await screen.findAllByTestId('pptx-comment');
  return written;
}

function edit() {
  act(() => {
    h.revision += 1;
    h.surface!.onEdit();
  });
}

beforeEach(() => {
  Object.assign(h, { exported: new Uint8Array([1, 2]), hasCharts: false, legacy: false, readOnly: false });
  h.comment.mockReset().mockReturnValue({ ok: true });
});

describe('pptx editor', () => {
  it('opening is not an edit; Save writes an edit into the file', async () => {
    const written = await open();
    expect(screen.getByTestId('pptx-save')).toBeDisabled();
    edit();
    fireEvent.click(screen.getByTestId('pptx-save'));
    await waitFor(() => expect(screen.getByTestId('pptx-save')).toBeDisabled());
    expect(written).toEqual([[1, 2]]);
  });

  it('a deck that cannot be exported is never written, and says why', async () => {
    const written = await open();
    h.exported = null;
    edit();
    fireEvent.click(screen.getByTestId('pptx-save'));
    expect(await screen.findByTestId('pptx-save-error')).toHaveTextContent('damaged slide');
    expect(screen.getByTestId('pptx-save')).toBeEnabled();
    expect(written).toEqual([]);
    h.exported = new Uint8Array([1]); // leaving the page exports once more
  });

  it('says that a deck has charts, only when it does', async () => {
    h.hasCharts = true;
    await open();
    expect(screen.getByTestId('pptx-charts')).toHaveAttribute('title', expect.stringContaining('Open in PowerPoint'));
  });

  it('comments are listed by slide, and each action goes to its comment', async () => {
    await open();
    expect(screen.getAllByRole('heading').map((el) => el.textContent)).toEqual(['Slide 1', 'Slide 3']);
    const [, second] = screen.getAllByTestId('pptx-comment');
    fireEvent.click(second);
    fireEvent.click(screen.getAllByTestId('pptx-comment-resolve')[1]);
    fireEvent.click(screen.getAllByTestId('pptx-comment-delete')[2]);
    expect(h.comment.mock.calls).toEqual([
      ['show', 'b'],
      ['resolve', 'b', true],
      ['delete', 'c'],
    ]);
  });

  it('a refused comment says why and keeps what was written', async () => {
    await open();
    act(() => h.surface!.onComment());
    expect(screen.getByTestId('pptx-comment-draft')).toHaveTextContent('Slide 2ten days');
    fireEvent.change(screen.getByTestId('pptx-comment-new-text'), { target: { value: 'Seven?' } });
    h.comment.mockReturnValue({ ok: false, reason: 'busy' });
    fireEvent.click(screen.getByTestId('pptx-comment-new-submit'));
    expect(await screen.findByTestId('pptx-comments-error')).toHaveTextContent('refused: busy');
    expect(screen.getByTestId('pptx-comment-new-text')).toHaveValue('Seven?');
    expect(h.comment).toHaveBeenLastCalledWith('add', expect.objectContaining({ slide: 1 }), 'Seven?', 'Noa');
  });

  it('old-format comments offer no Resolve, and a read-only deck offers no action at all', async () => {
    h.legacy = true;
    await open();
    expect(screen.queryByTestId('pptx-comment-resolve')).toBeNull();
    expect(screen.getAllByTestId('pptx-comment-delete')).toHaveLength(3);
    h.readOnly = true;
    document.body.innerHTML = '';
    await open();
    expect(screen.queryByTestId('pptx-save')).toBeNull();
    expect(screen.queryByTestId('pptx-comment-delete')).toBeNull();
  });
});

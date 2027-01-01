/**
 * The .docx editor's wiring (jsdom, no backend, no layout engine): the library's surface is a
 * stand-in the test edits through; reading and writing the file goes through a fake FSRef.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FSRef } from '@sdk';
import { blobBytes } from '../utils/blob-bytes';

const h = vi.hoisted(() => ({
  surface: null as null | {
    bytes: Uint8Array;
    readOnly: boolean;
    onEdit: () => void;
    onOpenFailure: () => void;
    onComment: () => void;
  },
  content: new Uint8Array(),
  revision: 0,
  paragraphs: [] as { blockId: string; text: string }[],
  selection: null as unknown,
  /** What an export waits for after taking the document. */
  exported: () => Promise.resolve(),
  applyCommentAction: vi.fn(),
  readOnly: false,
  diskChanged: () => {},
  /** Typing the editor has not reported yet; exporting the document reports it. */
  flush: () => {},
}));

vi.mock('@src/components/assets/editor/docx/docx-runtime', async () => {
  const { useEffect } = await import('react');
  return {
    loadLabels: () => Promise.resolve(undefined),
    readReview: () => Promise.resolve({ threads: [], hasTrackedChanges: true }),
    applyCommentAction: h.applyCommentAction,
    DocxSurface: (props: NonNullable<typeof h.surface> & { onEditor: (e: unknown) => void }) => {
      h.surface = props;
      const { bytes, onEditor } = props;
      useEffect(() => {
        h.content = bytes;
        let open = true;
        onEditor({
          save: () => {
            h.flush();
            const { buffer } = h.content.slice();
            return h.exported().then(() => buffer);
          },
          getDocumentHandle: () => (open ? { revision: h.revision, loadId: 'a' } : { revision: 0, loadId: '' }),
          getParagraphs: () => h.paragraphs,
          getSelectionRange: () => h.selection,
          exec: () => ({ replaceDocument: { ok: true } }),
        });
        return () => {
          open = false;
          onEditor(null);
        };
      }, [bytes, onEditor]);
      return <div data-testid="surface" />;
    },
  };
});
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useFileWatch: (_id: unknown, _path: unknown, onChange: () => void) => {
    h.diskChanged = onChange;
  },
}));
vi.mock('@src/hooks/useAuth', () => ({ useAuth: () => ({ currentUser: { name: 'Noa' } }) }));
vi.mock('@src/components/assets/editor/read-only', () => ({ useAssetReadOnly: () => h.readOnly }));
vi.mock('@src/components/assets/editor/AssetEditorHeader', () => ({
  AssetEditorHeader: ({ dirty, actions }: { dirty?: boolean; actions?: React.ReactNode }) => (
    <div>
      {dirty && <span data-testid="dirty">*</span>}
      {actions}
    </div>
  ),
}));

import { DocxAssetEditor } from '@src/components/assets/editor/docx/DocxAssetEditor';

const bytes = (...values: number[]) => new Uint8Array(values);

let files = 0;
function fakeFile(initial: Uint8Array) {
  const file = { bytes: initial, writes: 0, write: () => Promise.resolve(), missing: false };
  const fsRef = {
    path: '/p/docs/a.docx',
    vpath: `compute_node-1/p/docs/${++files}.docx`,
    watchId: 'compute_node-1',
    readBlob: () =>
      file.missing
        ? Promise.reject(Object.assign(new Error('gone'), { response: { status: 404 } }))
        : Promise.resolve({ arrayBuffer: () => Promise.resolve(file.bytes.slice().buffer) }),
    writeBlob: async (blob: Blob) => {
      await file.write();
      file.bytes = new Uint8Array(await blobBytes(blob));
      file.writes += 1;
    },
  } as unknown as FSRef;
  return { file, fsRef };
}

async function show(fsRef: FSRef) {
  const { unmount } = render(<DocxAssetEditor fsRef={fsRef} reloadKey={1} />);
  await screen.findByTestId('surface');
  await screen.findByTestId('docx-tracked-changes');
  return unmount;
}

async function open(initial = bytes(1)) {
  const { file, fsRef } = fakeFile(initial);
  await show(fsRef);
  return file;
}

function edit(next: Uint8Array) {
  act(() => {
    h.content = next;
    h.revision += 1;
    h.surface!.onEdit();
  });
}

const paragraphs = (...texts: string[]) => texts.map((text, i) => ({ blockId: `p${i}`, text }));

const pressSave = () => fireEvent.keyDown(window, { key: 's', metaKey: true });

beforeEach(() => {
  h.surface = null;
  h.readOnly = false;
  h.flush = () => {};
  h.exported = () => Promise.resolve();
  h.paragraphs = [];
  h.applyCommentAction.mockReset();
  // jsdom has no layout: every element reads as hidden, which the shortcut takes for a background tab.
  Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => document.body });
});

describe('docx editor', () => {
  it('opening is not an edit; Save and Cmd-S write an edit into the file', async () => {
    const file = await open();
    expect(screen.getByTestId('docx-save')).toBeDisabled();
    edit(bytes(1, 2));
    expect(screen.getByTestId('dirty')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('docx-save'));
    await waitFor(() => expect(screen.queryByTestId('dirty')).toBeNull());
    expect([...file.bytes]).toEqual([1, 2]);
    edit(bytes(1, 2, 3));
    pressSave();
    await waitFor(() => expect([...file.bytes]).toEqual([1, 2, 3]));
  });

  it('unsaved edits are there, still unsaved, after leaving the file and coming back', async () => {
    const { file, fsRef } = fakeFile(bytes(1));
    const leave = await show(fsRef);
    edit(bytes(1, 2));
    leave();
    await show(fsRef);
    expect([...h.surface!.bytes]).toEqual([1, 2]);
    expect(screen.getByTestId('dirty')).toBeInTheDocument();
    expect([...file.bytes]).toEqual([1]);
  });

  it.each([
    ['nothing since: the file is shown again', undefined, [1, 2]],
    ['more typed since: that is kept', bytes(1, 2, 3), [1, 2, 3]],
  ])('left while a save is writing, %s', async (_, more, shown) => {
    const { file, fsRef } = fakeFile(bytes(1));
    const leave = await show(fsRef);
    edit(bytes(1, 2));
    let release: (() => void) | undefined;
    file.write = () => new Promise((resolve) => (release = resolve));
    pressSave();
    await waitFor(() => expect(release).toBeDefined());
    if (more) edit(more);
    leave();
    await act(() => Promise.resolve(release!()));
    await waitFor(() => expect([...file.bytes]).toEqual([1, 2]));
    await show(fsRef);
    expect([...h.surface!.bytes]).toEqual(shown);
    expect(!!screen.queryByTestId('dirty')).toBe(!!more);
    file.write = () => Promise.resolve();
    pressSave(); // our own save is not a change by someone else
    await waitFor(() => expect([...file.bytes]).toEqual(shown));
  });

  it('Cmd-S right after a keystroke saves it, though the editor has not reported it yet', async () => {
    const file = await open();
    h.flush = () => {
      h.flush = () => {};
      h.content = bytes(1, 5);
      h.revision += 1;
      h.surface!.onEdit();
    };
    pressSave();
    await waitFor(() => expect([...file.bytes]).toEqual([1, 5]));
    await waitFor(() => expect(screen.queryByTestId('dirty')).toBeNull());
    pressSave();
    await act(() => Promise.resolve());
    expect(file.writes).toBe(1); // nothing new, nothing written
  });

  it.each(['exporting', 'writing'])('an edit made while a save is %s the document stays unsaved', async (step) => {
    const file = await open();
    let finish: (() => void) | undefined;
    const hold = () => new Promise<void>((resolve) => (finish = resolve));
    edit(bytes(2));
    if (step === 'exporting') h.exported = hold;
    else file.write = hold;
    pressSave();
    await waitFor(() => expect(finish).toBeDefined());
    edit(bytes(3));
    await act(() => Promise.resolve(finish!()));
    await waitFor(() => expect([...file.bytes]).toEqual([2]));
    expect(screen.getByTestId('dirty')).toBeInTheDocument();
  });

  it('a failed save is shown and the edit stays unsaved', async () => {
    const file = await open();
    file.write = () => Promise.reject(new Error('disk full'));
    edit(bytes(2));
    pressSave();
    expect(await screen.findByTestId('docx-save-error')).toHaveTextContent('disk full');
    expect(screen.getByTestId('dirty')).toBeInTheDocument();
  });

  it('reloads a change made on disk, but not over unsaved edits', async () => {
    const file = await open();
    file.bytes = bytes(7);
    act(() => h.diskChanged());
    await waitFor(() => expect([...h.surface!.bytes]).toEqual([7]));
    edit(bytes(8));
    file.bytes = bytes(9);
    await act(() => Promise.resolve(h.diskChanged()));
    expect([...h.surface!.bytes]).toEqual([7]);
  });

  describe('the file was changed by someone else while it has unsaved edits', () => {
    /** Edits [8] over a file that now holds [9], and presses Save. */
    const saveOver = async (leaveFirst = false) => {
      const { file, fsRef } = fakeFile(bytes(1));
      const leave = await show(fsRef);
      edit(bytes(8));
      if (leaveFirst) leave();
      file.bytes = bytes(9);
      if (leaveFirst) await show(fsRef);
      pressSave();
      await screen.findByTestId('file-conflict');
      expect(file.writes).toBe(0);
      expect(screen.getByTestId('dirty')).toBeInTheDocument();
      return file;
    };

    it.each([
      ['', false],
      [', also when it was left in between', true],
    ])('Save writes nothing and asks; Overwrite then writes the edits%s', async (_, leaveFirst) => {
      const file = await saveOver(leaveFirst);
      fireEvent.click(screen.getByTestId('file-conflict-overwrite'));
      await waitFor(() => expect([...file.bytes]).toEqual([8]));
      await waitFor(() => expect(screen.queryByTestId('file-conflict')).toBeNull());
      expect(screen.queryByTestId('dirty')).toBeNull();
    });

    it('Discard shows the file as it is now, with nothing left to save', async () => {
      const file = await saveOver();
      fireEvent.click(screen.getByTestId('file-conflict-discard'));
      await waitFor(() => expect([...h.surface!.bytes]).toEqual([9]));
      expect(screen.queryByTestId('file-conflict')).toBeNull();
      expect(screen.queryByTestId('dirty')).toBeNull();
      expect(file.writes).toBe(0);
    });

    it('a deleted file is written again without asking', async () => {
      const file = await open();
      edit(bytes(8));
      file.missing = true;
      pressSave();
      await waitFor(() => expect([...file.bytes]).toEqual([8]));
      expect(screen.queryByTestId('file-conflict')).toBeNull();
    });
  });

  describe('a comment being written on "charlie" while the document is edited', () => {
    const submitAfter = async (...texts: string[]) => {
      h.paragraphs = paragraphs('Alpha bravo charlie delta.', 'Echo charlie.');
      h.selection = { anchor: { blockId: 'p0', offset: 12 }, head: { blockId: 'p0', offset: 19 } };
      await open();
      act(() => h.surface!.onComment());
      fireEvent.change(screen.getByTestId('docx-comment-new-text'), { target: { value: 'Who?' } });
      h.paragraphs = paragraphs(...texts);
      edit(bytes(2));
      fireEvent.click(screen.getByTestId('docx-comment-new-submit'));
    };

    it.each([
      ['typing before it', ['Inserted Alpha bravo charlie delta.', 'Echo charlie.'], ['p0', 21], ['p0', 28]],
      ['a new paragraph before it', ['Alpha', 'bravo charlie delta.', 'Echo charlie.'], ['p1', 6], ['p1', 13]],
      ['typing inside it', ['Alpha bravo chaZZrlie delta.', 'Echo charlie.'], ['p0', 12], ['p0', 21]],
      ['typing after it', ['Alpha bravo charlie delta.', 'Echo charlie. More.'], ['p0', 12], ['p0', 19]],
    ])('%s: lands on the same words', async (_, texts, [fromId, from], [toId, to]) => {
      await submitAfter(...texts);
      await waitFor(() => expect(h.applyCommentAction).toHaveBeenCalledTimes(1));
      expect(h.applyCommentAction.mock.calls[0][1]).toMatchObject({
        from: { blockId: fromId, offset: from },
        to: { blockId: toId, offset: to },
      });
    });

    it('deleting it: says so, keeps what was written, and writes no comment', async () => {
      await submitAfter('Alpha bravo delta.', 'Echo charlie.');
      expect(await screen.findByTestId('docx-comments-error')).toHaveTextContent('Select the text again');
      expect(screen.getByTestId('docx-comment-new-text')).toHaveValue('Who?');
      expect(h.applyCommentAction).not.toHaveBeenCalled();
    });
  });

  it('read-only: no Save, and the shortcut writes nothing', async () => {
    h.readOnly = true;
    const file = await open();
    expect(h.surface!.readOnly).toBe(true);
    expect(screen.queryByTestId('docx-save')).toBeNull();
    edit(bytes(2));
    pressSave();
    await act(() => Promise.resolve());
    expect(file.writes).toBe(0);
  });

  it('says so when the file is not a Word document', async () => {
    await open();
    act(() => h.surface!.onOpenFailure());
    expect(await screen.findByTestId('docx-error')).toBeInTheDocument();
  });
});

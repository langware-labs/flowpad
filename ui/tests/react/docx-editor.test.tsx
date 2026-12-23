/**
 * The .docx editor's wiring (jsdom, no backend, no layout engine): the library's surface is a
 * stand-in the test edits through; reading and writing the file goes through a fake FSRef.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FSRef } from '@sdk';
import { blobBytes } from '../utils/blob-bytes';

const h = vi.hoisted(() => ({
  surface: null as null | { bytes: Uint8Array; readOnly: boolean; onEdit: () => void; onOpenFailure: () => void },
  content: new Uint8Array(),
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
    applyCommentAction: vi.fn(),
    DocxSurface: (props: NonNullable<typeof h.surface> & { onEditor: (e: unknown) => void }) => {
      h.surface = props;
      const { bytes, onEditor } = props;
      useEffect(() => {
        h.content = bytes;
        onEditor({
          save: () => {
            h.flush();
            return Promise.resolve(h.content.slice().buffer);
          },
          getParagraphs: () => [],
          getSelectionRange: () => null,
        });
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

function fakeFile(initial: Uint8Array) {
  const file = { bytes: initial, writes: 0, write: () => Promise.resolve() };
  const fsRef = {
    path: '/p/docs/a.docx',
    watchId: 'compute_node-1',
    readBlob: () => Promise.resolve({ arrayBuffer: () => Promise.resolve(file.bytes.slice().buffer) }),
    writeBlob: async (blob: Blob) => {
      await file.write();
      file.bytes = new Uint8Array(await blobBytes(blob));
      file.writes += 1;
    },
  } as unknown as FSRef;
  return { file, fsRef };
}

async function open(initial = bytes(1)) {
  const { file, fsRef } = fakeFile(initial);
  render(<DocxAssetEditor fsRef={fsRef} reloadKey={1} />);
  await screen.findByTestId('surface');
  await screen.findByTestId('docx-tracked-changes');
  return file;
}

function edit(next: Uint8Array) {
  act(() => {
    h.content = next;
    h.surface!.onEdit();
  });
}

const pressSave = () => fireEvent.keyDown(window, { key: 's', metaKey: true });

beforeEach(() => {
  h.surface = null;
  h.readOnly = false;
  h.flush = () => {};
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

  it('Cmd-S right after a keystroke saves it, though the editor has not reported it yet', async () => {
    const file = await open();
    h.flush = () => {
      h.flush = () => {};
      h.content = bytes(1, 5);
      h.surface!.onEdit();
    };
    pressSave();
    await waitFor(() => expect([...file.bytes]).toEqual([1, 5]));
    await waitFor(() => expect(screen.queryByTestId('dirty')).toBeNull());
    pressSave();
    await act(() => Promise.resolve());
    expect(file.writes).toBe(1); // nothing new, nothing written
  });

  it('an edit made while a save is writing stays unsaved', async () => {
    const file = await open();
    let finish: (() => void) | undefined;
    file.write = () => new Promise((resolve) => (finish = resolve));
    edit(bytes(2));
    pressSave();
    await waitFor(() => expect(finish).toBeDefined());
    edit(bytes(3));
    await act(() => Promise.resolve(finish!()));
    await waitFor(() => expect(file.writes).toBe(1));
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

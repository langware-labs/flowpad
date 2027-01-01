/**
 * The .xlsx editor's wiring (jsdom, no backend, no canvas).
 *
 * Univer draws on a canvas jsdom does not have, so `univer-runtime`'s `mountWorkbook`
 * is replaced by a stand-in that holds the snapshot and lets the test make an edit.
 * Everything else is real: the file is read with ExcelJS, the edit is diffed and written
 * into the original bytes, and what `writeBlob` received is read back.
 *
 *  - SpreadsheetAssetEditor: .xlsx → this editor, .csv → the CSV grid; Save is offered
 *    only for an editable workbook and enabled only with unsaved edits; a workbook a
 *    save would damage shows the read-only badge instead.
 *  - UniverXlsxEditor: save writes the edit into the file; unsaved edits are not
 *    replaced by an out-of-band reload; the echo of its own save does not remount the
 *    grid; a failed write is reported and the edits stay unsaved.
 */
import * as fs from 'fs';
import * as path from 'path';
import ExcelJS from 'exceljs';
import { createRef } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IWorkbookData } from '@univerjs/presets';
import type { FSRef, Spreadsheet } from '@sdk';
import { blobBytes } from '../utils/blob-bytes';

interface FakeMount {
  data: IWorkbookData;
  readOnly: boolean;
  onEdit: () => void;
  disposed: boolean;
}
const mounts: FakeMount[] = [];

vi.mock('@src/components/assets/editor/spreadsheet/univer-runtime', async () => {
  const model = await vi.importActual<typeof import('@src/components/assets/editor/spreadsheet/xlsx-model')>(
    '@src/components/assets/editor/spreadsheet/xlsx-model',
  );
  return {
    hasEdits: model.hasEdits,
    univerToWorkbook: model.univerToWorkbook,
    workbookToUniver: model.workbookToUniver,
    mountWorkbook: (options: { data: IWorkbookData; readOnly: boolean; onEdit: () => void }) => {
      const mount: FakeMount = {
        data: options.data,
        readOnly: options.readOnly,
        onEdit: options.onEdit,
        disposed: false,
      };
      mounts.push(mount);
      return {
        snapshot: () => JSON.parse(JSON.stringify(mount.data)) as IWorkbookData,
        setDarkMode: () => {},
        dispose: () => {
          mount.disposed = true;
        },
      };
    },
  };
});

vi.mock('@src/components/assets/editor/AssetEditorHeader', () => ({
  AssetEditorHeader: ({ dirty, actions }: { dirty?: boolean; actions?: React.ReactNode }) => (
    <div data-testid="header">
      {dirty && <span data-testid="dirty-marker">*</span>}
      {actions}
    </div>
  ),
}));

vi.mock('@src/components/assets/editor/spreadsheet/CsvGrid', () => ({
  CsvGrid: () => <div data-testid="csv-grid" />,
}));

import { SpreadsheetAssetEditor } from '@src/components/assets/editor/spreadsheet/SpreadsheetAssetEditor';
import {
  UniverXlsxEditor,
  type UniverXlsxEditorHandle,
} from '@src/components/assets/editor/spreadsheet/UniverXlsxEditor';

const FIXTURES = path.join(__dirname, '..', 'fixtures', 'xlsx');

function fixtureBytes(name: string): ArrayBuffer {
  return new Uint8Array(fs.readFileSync(path.join(FIXTURES, name))).buffer;
}

let files = 0;
/** An FSRef over one in-memory file: `readBlob` serves `bytes`, `writeBlob` replaces them. */
function fakeFsRef(name: string, bytes: ArrayBuffer) {
  const state = {
    bytes,
    started: 0,
    writes: [] as ArrayBuffer[],
    failWith: null as string | null,
    /** What a write waits for before the file is stored. */
    gate: Promise.resolve(),
  };
  const ref = {
    path: `/project/${name}`,
    vpath: `compute_node-1/project/${++files}/${name}`,
    readBlob: vi.fn(() => Promise.resolve({ arrayBuffer: () => Promise.resolve(state.bytes) } as unknown as Blob)),
    writeBlob: vi.fn(async (blob: Blob) => {
      state.started += 1;
      await state.gate;
      if (state.failWith) throw new Error(state.failWith);
      state.bytes = await blobBytes(blob);
      state.writes.push(state.bytes);
    }),
    open: vi.fn(),
  };
  return { state, readBlob: ref.readBlob, fsRef: ref as unknown as FSRef };
}

function fakeSpreadsheet(format: string) {
  const markEdit = vi.fn();
  return {
    markEdit,
    spreadsheet: { format, updated_date: '2026-12-17T10:00:00Z', markEdit } as unknown as Spreadsheet,
  };
}

/** What a person typing into B6 does to the workbook Univer holds. */
function typeIntoB6(mount: FakeMount, value: number) {
  const sheet = mount.data.sheets[mount.data.sheetOrder[0]];
  const cells = sheet.cellData as Record<number, Record<number, { v?: unknown }>>;
  cells[5][1] = { ...cells[5][1], v: value };
  act(() => mount.onEdit());
}

const valueInB6 = ({ data }: FakeMount) => data.sheets[data.sheetOrder[0]].cellData?.[5]?.[1]?.v;

/** What the "+" beside the sheet tabs does. */
function addSheet(mount: FakeMount) {
  mount.data.sheetOrder.push('added');
  mount.data.sheets.added = { id: 'added', name: 'Added', cellData: { 0: { 0: { v: 'new' } } } };
  act(() => mount.onEdit());
}

async function cellValue(bytes: ArrayBuffer, ref: string): Promise<unknown> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(bytes);
  return wb.worksheets[0].getCell(ref).value;
}

async function sheetNames(bytes: ArrayBuffer): Promise<string[]> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(bytes);
  return wb.worksheets.map((ws) => ws.name);
}

beforeEach(() => {
  mounts.length = 0;
});

describe('SpreadsheetAssetEditor', () => {
  it('opens an .xlsx in the workbook editor with Save disabled until there is an edit', async () => {
    const { fsRef } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={fakeSpreadsheet('xlsx').spreadsheet} />);

    await waitFor(() => expect(mounts).toHaveLength(1));
    expect(screen.getByTestId('xlsx-grid')).toBeTruthy();
    expect(screen.queryByTestId('csv-grid')).toBeNull();
    expect(mounts[0].readOnly).toBe(false);
    expect(screen.queryByTestId('xlsx-readonly-badge')).toBeNull();
    expect(screen.getByTestId<HTMLButtonElement>('xlsx-save').disabled).toBe(true);
    expect(screen.queryByTestId('dirty-marker')).toBeNull();

    typeIntoB6(mounts[0], 3.5);
    expect(screen.getByTestId<HTMLButtonElement>('xlsx-save').disabled).toBe(false);
    expect(screen.getByTestId('dirty-marker')).toBeTruthy();
  });

  it('Save writes the edit into the file and clears the unsaved marker', async () => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const { spreadsheet, markEdit } = fakeSpreadsheet('xlsx');
    render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={spreadsheet} />);
    await waitFor(() => expect(mounts).toHaveLength(1));

    typeIntoB6(mounts[0], 3.5);
    expect(markEdit).toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('xlsx-save'));

    await waitFor(() => expect(state.writes).toHaveLength(1));
    await waitFor(() => expect(screen.queryByTestId('dirty-marker')).toBeNull());
    expect(await cellValue(state.writes[0], 'B6')).toBe(3.5);
    expect(await cellValue(state.writes[0], 'E18')).toMatchObject({ formula: 'SUM(E16:E17)' });
  });

  /** Open the file; returns what leaves it. */
  const show = (fsRef: FSRef) =>
    render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={fakeSpreadsheet('xlsx').spreadsheet} />).unmount;

  it('unsaved edits are there, still unsaved, after leaving the file and coming back', async () => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const leave = show(fsRef);
    await waitFor(() => expect(mounts).toHaveLength(1));
    typeIntoB6(mounts[0], 4);
    leave();

    show(fsRef);
    await waitFor(() => expect(mounts).toHaveLength(2));
    expect(valueInB6(mounts[1])).toBe(4);
    expect(screen.getByTestId('dirty-marker')).toBeTruthy();
    expect(state.writes).toHaveLength(0);
    fireEvent.click(screen.getByTestId('xlsx-save'));
    await waitFor(() => expect(screen.queryByTestId('dirty-marker')).toBeNull());
    expect(await cellValue(state.bytes, 'B6')).toBe(4);
  });

  it.each([
    ['nothing since: the file is shown again', undefined, 4],
    ['more typed since: that is kept', 5, 5],
  ])('left while a save is writing, %s', async (_, more, shown) => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const leave = show(fsRef);
    await waitFor(() => expect(mounts).toHaveLength(1));
    typeIntoB6(mounts[0], 4);
    let release = () => {};
    state.gate = new Promise((resolve) => (release = resolve));
    fireEvent.click(screen.getByTestId('xlsx-save'));
    await waitFor(() => expect(state.started).toBe(1));
    if (more) typeIntoB6(mounts[0], more);
    leave();
    await act(() => Promise.resolve(release()));
    await waitFor(() => expect(state.writes).toHaveLength(1));
    show(fsRef);
    await waitFor(() => expect(mounts).toHaveLength(2));
    expect(valueInB6(mounts[1])).toBe(shown);
    expect(!!screen.queryByTestId('dirty-marker')).toBe(!!more);
    fireEvent.click(screen.getByTestId('xlsx-save')); // our own save is not a change by someone else
    await waitFor(async () => expect(await cellValue(state.bytes, 'B6')).toBe(shown));
  });

  describe('the file was changed by someone else while it has unsaved edits', () => {
    /** B6 = 4 is typed, the file is replaced by another workbook, and Save is pressed. */
    async function saveOver() {
      const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
      show(fsRef);
      await waitFor(() => expect(mounts).toHaveLength(1));
      typeIntoB6(mounts[0], 4);
      state.bytes = fixtureBytes('styles.xlsx');
      fireEvent.click(screen.getByTestId('xlsx-save'));
      await screen.findByTestId('file-conflict');
      expect(state.writes).toHaveLength(0);
      expect(screen.getByTestId('dirty-marker')).toBeTruthy();
      return state;
    }

    it('Save writes nothing and asks; Overwrite then writes the edits', async () => {
      const state = await saveOver();
      fireEvent.click(screen.getByTestId('file-conflict-overwrite'));
      await waitFor(() => expect(screen.queryByTestId('dirty-marker')).toBeNull());
      expect(screen.queryByTestId('file-conflict')).toBeNull();
      expect(await sheetNames(state.bytes)).toEqual(['Invoice']);
      expect(await cellValue(state.bytes, 'B6')).toBe(4);
    });

    it('Discard shows the file as it is now, with nothing left to save', async () => {
      const state = await saveOver();
      fireEvent.click(screen.getByTestId('file-conflict-discard'));
      await waitFor(() => expect(mounts).toHaveLength(2));
      expect(mounts[0].disposed).toBe(true);
      expect(mounts[1].data.sheets[mounts[1].data.sheetOrder[0]].name).toBe('Styles');
      expect(screen.queryByTestId('file-conflict')).toBeNull();
      expect(screen.queryByTestId('dirty-marker')).toBeNull();
      expect(state.writes).toHaveLength(0);
    });
  });

  describe('editing while a save is writing the file', () => {
    /** An added sheet and B6 = 4 are being written, and B6 = 5 has been typed since; `finish` lets the write end. */
    async function editDuringSave() {
      const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
      render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={fakeSpreadsheet('xlsx').spreadsheet} />);
      await waitFor(() => expect(mounts).toHaveLength(1));
      addSheet(mounts[0]);
      typeIntoB6(mounts[0], 4);
      let release = () => {};
      state.gate = new Promise((resolve) => (release = resolve));
      fireEvent.click(screen.getByTestId('xlsx-save'));
      await waitFor(() => expect(state.started).toBe(1));
      typeIntoB6(mounts[0], 5);
      return { state, finish: () => act(() => Promise.resolve(release())) };
    }

    it('the newer edit stays on screen and unsaved, and the next save writes it', async () => {
      const { state, finish } = await editDuringSave();
      await finish();
      await waitFor(() => expect(state.writes).toHaveLength(1));
      expect(await cellValue(state.bytes, 'B6')).toBe(4);
      expect(screen.getByTestId('dirty-marker')).toBeTruthy();

      fireEvent.click(screen.getByTestId('xlsx-save'));
      await waitFor(() => expect(screen.queryByTestId('dirty-marker')).toBeNull());
      expect(await cellValue(state.bytes, 'B6')).toBe(5);
      expect(await sheetNames(state.bytes)).toEqual(['Invoice', 'Added']);
      expect(mounts).toHaveLength(1);
    });

    it('Save pressed again meanwhile writes the newer edit after the first write', async () => {
      const { state, finish } = await editDuringSave();
      fireEvent.click(screen.getByTestId('xlsx-save'));
      await finish();
      await waitFor(() => expect(screen.queryByTestId('dirty-marker')).toBeNull());
      expect(await cellValue(state.bytes, 'B6')).toBe(5);
    });
  });

  it('opens a workbook with a chart read-only: a badge naming why, and no Save', async () => {
    const { fsRef } = fakeFsRef('with-chart.xlsx', fixtureBytes('with-chart.xlsx'));
    render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={fakeSpreadsheet('xlsx').spreadsheet} />);

    await waitFor(() => expect(screen.getByTestId('xlsx-readonly-badge')).toBeTruthy());
    expect(mounts[0].readOnly).toBe(true);
    expect(screen.getByTestId('xlsx-readonly-badge').getAttribute('title')).toContain('charts');
    expect(screen.queryByTestId('xlsx-save')).toBeNull();
  });

  it('opens a .csv in the CSV grid, never loading the workbook editor', () => {
    const { fsRef } = fakeFsRef('data.csv', new ArrayBuffer(0));
    render(<SpreadsheetAssetEditor fsRef={fsRef} spreadsheet={fakeSpreadsheet('csv').spreadsheet} />);
    expect(screen.getByTestId('csv-grid')).toBeTruthy();
    expect(screen.queryByTestId('xlsx-grid')).toBeNull();
    expect(screen.queryByTestId('xlsx-save')).toBeNull();
    expect(mounts).toHaveLength(0);
  });
});

describe('UniverXlsxEditor', () => {
  it('keeps unsaved edits when the file changes underneath, and reloads once they are saved', async () => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const handle = createRef<UniverXlsxEditorHandle>();
    const { rerender } = render(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="1" />);
    await waitFor(() => expect(mounts).toHaveLength(1));

    typeIntoB6(mounts[0], 4);
    state.bytes = fixtureBytes('styles.xlsx'); // an agent rewrote the file
    rerender(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="2" />);
    await act(async () => {});
    expect(mounts).toHaveLength(1); // not replaced
    expect(mounts[0].disposed).toBe(false);
  });

  it('does not remount the grid for the echo of its own save, but does for a real change', async () => {
    const { fsRef, state, readBlob } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const handle = createRef<UniverXlsxEditorHandle>();
    const { rerender } = render(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="1" />);
    await waitFor(() => expect(mounts).toHaveLength(1));

    typeIntoB6(mounts[0], 4);
    await act(async () => {
      await handle.current!.save();
    });
    expect(state.writes).toHaveLength(1);

    rerender(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="2" />); // the save moved updated_date
    await waitFor(() => expect(readBlob).toHaveBeenCalledTimes(3)); // opening, the save's own check, this
    await act(async () => {});
    expect(mounts).toHaveLength(1);

    state.bytes = fixtureBytes('styles.xlsx');
    rerender(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="3" />);
    await waitFor(() => expect(mounts).toHaveLength(2));
    expect(mounts[0].disposed).toBe(true);
    expect(mounts[1].data.sheets[mounts[1].data.sheetOrder[0]].name).toBe('Styles');
  });

  it('writes nothing when nothing was edited', async () => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const handle = createRef<UniverXlsxEditorHandle>();
    render(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="1" />);
    await waitFor(() => expect(mounts).toHaveLength(1));
    await act(async () => {
      await handle.current!.save();
    });
    expect(state.writes).toHaveLength(0);
  });

  it('reports a failed write and keeps the edits unsaved', async () => {
    const { fsRef, state } = fakeFsRef('invoice.xlsx', fixtureBytes('invoice.xlsx'));
    const handle = createRef<UniverXlsxEditorHandle>();
    const onSaveError = vi.fn();
    const onDirtyChange = vi.fn();
    render(
      <UniverXlsxEditor
        ref={handle}
        fsRef={fsRef}
        reloadKey="1"
        onSaveError={onSaveError}
        onDirtyChange={onDirtyChange}
      />,
    );
    await waitFor(() => expect(mounts).toHaveLength(1));

    typeIntoB6(mounts[0], 4);
    state.failWith = 'disk full';
    await act(async () => {
      await handle.current!.save();
    });
    expect(onSaveError).toHaveBeenLastCalledWith('disk full');
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);

    state.failWith = null;
    await act(async () => {
      await handle.current!.save();
    });
    expect(onSaveError).toHaveBeenLastCalledWith(null);
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
    expect(await cellValue(state.writes[0], 'B6')).toBe(4);
  });

  it('never writes a read-only workbook', async () => {
    const { fsRef, state } = fakeFsRef('with-chart.xlsx', fixtureBytes('with-chart.xlsx'));
    const handle = createRef<UniverXlsxEditorHandle>();
    const onReadOnlyReason = vi.fn();
    render(<UniverXlsxEditor ref={handle} fsRef={fsRef} reloadKey="1" onReadOnlyReason={onReadOnlyReason} />);
    await waitFor(() => expect(onReadOnlyReason).toHaveBeenCalledWith('charts'));
    await act(async () => {
      await handle.current!.save();
    });
    expect(state.writes).toHaveLength(0);
  });
});

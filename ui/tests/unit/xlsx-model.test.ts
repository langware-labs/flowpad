/**
 * The .xlsx ⇄ Univer snapshot mapping of the spreadsheet editor (pure, no DOM, no backend).
 *
 *  - reading: fills, fonts, borders, alignment, number formats, widths, merges, frozen
 *    panes and formulas of the openpyxl-written fixtures land in the snapshot;
 *  - saving: an edit is written INTO the original file — the edited cell changes and
 *    every other cell, style and formula stays what it was, as do the features the
 *    editor does not model (conditional formats, validations, defined names, notes);
 *  - a file with a part ExcelJS drops on write (a chart), or one it cannot load whole (an
 *    openpyxl comment), still opens — read-only, naming why.
 *
 * Fixtures: tests/fixtures/xlsx (see generate_fixtures.py there).
 */
import * as fs from 'fs';
import * as path from 'path';
import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';
import type { ICellData, IStyleData, IWorkbookData } from '@univerjs/presets';
import {
  hasEdits,
  listZipEntries,
  readOnlyReason,
  UNREADABLE_PARTS,
  univerToWorkbook,
  workbookToUniver,
} from '@src/components/assets/editor/spreadsheet/xlsx-model';

const FIXTURES = path.join(__dirname, '..', 'fixtures', 'xlsx');

function fixture(name: string): ArrayBuffer {
  const b = fs.readFileSync(path.join(FIXTURES, name));
  return new Uint8Array(b).buffer;
}

/** `A1`-style address → the snapshot's cell on the first (or named) sheet. */
function cellAt(snapshot: IWorkbookData, ref: string, sheetIndex = 0): ICellData | undefined {
  const m = /^([A-Z]+)(\d+)$/.exec(ref)!;
  let col = 0;
  for (const ch of m[1]) col = col * 26 + (ch.charCodeAt(0) - 64);
  const sheet = snapshot.sheets[snapshot.sheetOrder[sheetIndex]];
  return (sheet.cellData as Record<number, Record<number, ICellData>>)[Number(m[2]) - 1]?.[col - 1];
}

function setCell(snapshot: IWorkbookData, ref: string, patch: ICellData, sheetIndex = 0): void {
  const m = /^([A-Z]+)(\d+)$/.exec(ref)!;
  let col = 0;
  for (const ch of m[1]) col = col * 26 + (ch.charCodeAt(0) - 64);
  const sheet = snapshot.sheets[snapshot.sheetOrder[sheetIndex]];
  const data = sheet.cellData as Record<number, Record<number, ICellData>>;
  const row = (data[Number(m[2]) - 1] ??= {});
  row[col - 1] = { ...(row[col - 1] ?? {}), ...patch };
}

function styleOf(snapshot: IWorkbookData, ref: string, sheetIndex = 0): IStyleData {
  const s = cellAt(snapshot, ref, sheetIndex)?.s;
  if (!s) return {};
  return typeof s === 'string' ? (snapshot.styles[s] as IStyleData) : s;
}

/** Every cell of a file as `Sheet!A1 → {value, style}` — the file's meaning, for before/after comparison. */
async function dump(buf: ArrayBuffer): Promise<Record<string, string>> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(buf);
  const out: Record<string, string> = {};
  wb.eachSheet((ws) => {
    ws.eachRow({ includeEmpty: false }, (row) => {
      row.eachCell({ includeEmpty: true }, (cell) => {
        const value = cell.formula ? { formula: cell.formula } : cell.value;
        out[`${ws.name}!${cell.address}`] = canonical({ value, style: cell.style });
      });
    });
  });
  return out;
}

/** JSON with sorted keys: the same style reads back with its keys in file order, which a save may change. */
function canonical(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) =>
    v && typeof v === 'object' && !Array.isArray(v) && !(v instanceof Date)
      ? Object.fromEntries(Object.entries(v as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b)))
      : v,
  );
}

const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

describe('xlsx → snapshot', () => {
  it('reads the invoice: fills, borders, number formats, widths and formulas', async () => {
    const { snapshot, readOnlyReason: reason } = await workbookToUniver(fixture('invoice.xlsx'));
    expect(reason).toBeNull();
    expect(snapshot.sheetOrder).toHaveLength(1);
    expect(snapshot.sheets[snapshot.sheetOrder[0]].name).toBe('Invoice');

    expect(cellAt(snapshot, 'B6')).toMatchObject({ v: 3, t: 2 });
    expect(styleOf(snapshot, 'B6').bg).toEqual({ rgb: '#FFFF00' }); // input → yellow
    expect(styleOf(snapshot, 'A16').bg).toEqual({ rgb: '#D9D9D9' }); // from another table → grey
    expect(styleOf(snapshot, 'C16').bg).toEqual({ rgb: '#BDD7EE' }); // calculated → blue
    expect(styleOf(snapshot, 'B6').n).toEqual({ pattern: '0.0000' });
    expect(styleOf(snapshot, 'B7').n).toEqual({ pattern: '0%' });
    expect(styleOf(snapshot, 'B6').bd?.t).toEqual({ s: 1, cl: { rgb: '#808080' } });
    expect(styleOf(snapshot, 'A5')).toMatchObject({ ff: 'Arial', fs: 10, bl: 1 });

    expect(cellAt(snapshot, 'C16')?.f).toBe('=IF(D11="Yes",C11/(1+$B$7),C11)');
    expect(cellAt(snapshot, 'E18')?.f).toBe('=SUM(E16:E17)');

    const columns = snapshot.sheets[snapshot.sheetOrder[0]].columnData as Record<number, { w: number }>;
    expect(columns[0].w).toBeGreaterThan(columns[1].w); // A (28) is wider than B (24)
  });

  it('reads fonts, alignment, borders, dates, booleans, merges, row heights and the frozen pane', async () => {
    const { snapshot } = await workbookToUniver(fixture('styles.xlsx'));
    expect(styleOf(snapshot, 'A1')).toMatchObject({ ff: 'Arial', fs: 14, bl: 1, it: 1, cl: { rgb: '#FF0000' } });
    expect(styleOf(snapshot, 'B1')).toMatchObject({ ul: { s: 1 }, st: { s: 1 } });
    expect(styleOf(snapshot, 'A2')).toMatchObject({ ht: 2, vt: 1, tb: 3 });
    expect(styleOf(snapshot, 'A3').bd).toEqual({
      l: { s: 8, cl: { rgb: '#0000FF' } },
      b: { s: 7, cl: { rgb: '#000000' } },
    });
    expect(cellAt(snapshot, 'A4')).toMatchObject({ v: 1234.5, t: 2 });
    expect(styleOf(snapshot, 'A4').n).toEqual({ pattern: '#,##0.00' });
    // 2026-12-17 as an Excel serial date, shown through its date format.
    expect(cellAt(snapshot, 'A5')).toMatchObject({ v: 46373, t: 2 });
    expect(styleOf(snapshot, 'A5').n).toEqual({ pattern: 'yyyy-mm-dd' });
    expect(cellAt(snapshot, 'A6')).toMatchObject({ v: 1, t: 3 });

    const sheet = snapshot.sheets[snapshot.sheetOrder[0]];
    expect(sheet.mergeData).toEqual([{ startRow: 6, startColumn: 0, endRow: 6, endColumn: 2 }]);
    expect(cellAt(snapshot, 'B7')).toBeUndefined(); // only the merge's anchor carries the value
    expect((sheet.rowData as Record<number, { h: number }>)[1].h).toBe(60); // 45pt
    expect(sheet.freeze).toMatchObject({ xSplit: 1, ySplit: 1 });
  });

  it('reads every sheet, with cross-sheet formulas', async () => {
    const { snapshot } = await workbookToUniver(fixture('multi-sheet.xlsx'));
    expect(snapshot.sheetOrder.map((id) => snapshot.sheets[id].name)).toEqual(['Data', 'Summary Sheet']);
    expect(cellAt(snapshot, 'A1', 1)?.f).toBe('=SUM(Data!A1:A3)');
    expect(cellAt(snapshot, 'A2', 0)).toMatchObject({ v: 20 });
  });

  it('reports a workbook with a chart as read-only, naming the part', async () => {
    const { snapshot, readOnlyReason: reason } = await workbookToUniver(fixture('with-chart.xlsx'));
    expect(reason).toBe('charts');
    expect(cellAt(snapshot, 'A3')).toMatchObject({ v: 8 }); // still readable
  });

  it('opens a file ExcelJS cannot load whole — cells and styles, read-only', async () => {
    const { snapshot, readOnlyReason: reason } = await workbookToUniver(fixture('with-comment.xlsx'));
    expect(reason).toBe(UNREADABLE_PARTS);
    expect(cellAt(snapshot, 'A1')).toMatchObject({ v: 5 });
    expect(styleOf(snapshot, 'A1').bg).toEqual({ rgb: '#FFFF00' });
  });

  it('names each kind of part a save would lose, once', () => {
    expect(readOnlyReason(['xl/workbook.xml', 'xl/worksheets/sheet1.xml'])).toBeNull();
    expect(readOnlyReason(['xl/charts/chart1.xml', 'xl/charts/chart2.xml', 'xl/vbaProject.bin'])).toBe('charts, macros');
    expect(readOnlyReason(['xl/pivotTables/pivotTable1.xml', 'xl/pivotCache/pivotCacheDefinition1.xml'])).toBe('pivot tables');
  });

  it('lists the entries of a zip from its central directory', () => {
    const names = listZipEntries(fixture('with-chart.xlsx'));
    expect(names).toContain('xl/workbook.xml');
    expect(names.some((n) => n.startsWith('xl/charts/'))).toBe(true);
    expect(listZipEntries(new ArrayBuffer(8))).toEqual([]);
  });
});

describe('snapshot → xlsx (patch of the original)', () => {
  it('sees no edit in an untouched snapshot, nor in a recalculated formula result', async () => {
    const { snapshot } = await workbookToUniver(fixture('invoice.xlsx'));
    const current = clone(snapshot);
    expect(hasEdits(snapshot, current)).toBe(false);
    setCell(current, 'E18', { v: 160000, t: 2 }); // the formula engine filled its result in
    expect(hasEdits(snapshot, current)).toBe(false);
    setCell(current, 'B6', { v: 3.5 });
    expect(hasEdits(snapshot, current)).toBe(true);
  });

  it('writes one edited value and leaves every other cell, style and formula as it was', async () => {
    const original = fixture('invoice.xlsx');
    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    setCell(current, 'B6', { v: 3.5 });
    setCell(current, 'D16', { v: 142372.88 }); // recalculated dependants
    setCell(current, 'E18', { v: 186880 });

    const saved = await univerToWorkbook(snapshot, current, original);
    const before = await dump(original);
    const after = await dump(saved);

    expect(Object.keys(after).sort()).toEqual(Object.keys(before).sort());
    for (const address of Object.keys(before)) {
      if (address === 'Invoice!B6') continue;
      expect(after[address], address).toBe(before[address]);
    }
    expect(JSON.parse(after['Invoice!B6']).value).toBe(3.5);
    expect(JSON.parse(after['Invoice!B6']).style).toEqual(JSON.parse(before['Invoice!B6']).style);

    // The recalculated result rides along as the formula's cached value.
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(saved);
    expect(wb.getWorksheet('Invoice')!.getCell('E18').value).toMatchObject({ formula: 'SUM(E16:E17)', result: 186880 });
  });

  it('reads back what it wrote: values, formulas, cleared cells and new cells', async () => {
    const original = fixture('invoice.xlsx');
    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    setCell(current, 'A11', { v: 'Consulting', t: 1 });
    setCell(current, 'G1', { f: '=B6*2', v: 6, t: 2 });
    setCell(current, 'G2', { v: 1, t: 3 });
    setCell(current, 'A12', { v: '' });

    const reread = (await workbookToUniver(await univerToWorkbook(snapshot, current, original))).snapshot;
    expect(cellAt(reread, 'A11')).toMatchObject({ v: 'Consulting', t: 1 });
    expect(cellAt(reread, 'G1')).toMatchObject({ f: '=B6*2', v: 6 });
    expect(cellAt(reread, 'G2')).toMatchObject({ v: 1, t: 3 });
    expect(cellAt(reread, 'A12')?.v).toBeUndefined();
    expect(styleOf(reread, 'A12').bg).toEqual({ rgb: '#FFFF00' }); // cleared, not unstyled
    expect(cellAt(reread, 'C16')?.f).toBe('=IF(D11="Yes",C11/(1+$B$7),C11)');
  });

  it('writes a style change onto its cell only — not onto the cells that shared its format', async () => {
    const original = fixture('invoice.xlsx');
    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    const restyled: IStyleData = {
      ...styleOf(snapshot, 'B6'),
      bg: { rgb: '#ff0000' },
      bl: 1,
      cl: { rgb: 'rgb(0, 0, 255)' },
      ht: 2,
      n: { pattern: '0.00' },
    };
    setCell(current, 'B6', { s: restyled });

    const reread = (await workbookToUniver(await univerToWorkbook(snapshot, current, original))).snapshot;
    expect(styleOf(reread, 'B6')).toMatchObject({
      bg: { rgb: '#FF0000' },
      bl: 1,
      cl: { rgb: '#0000FF' },
      ht: 2,
      n: { pattern: '0.00' },
      ff: 'Arial',
    });
    expect(styleOf(reread, 'B6').bd).toEqual(styleOf(snapshot, 'B6').bd);
    // B7 was written with the same fill, font and border as B6.
    expect(styleOf(reread, 'B7')).toEqual(styleOf(snapshot, 'B7'));
    expect(styleOf(reread, 'A11')).toEqual(styleOf(snapshot, 'A11'));
  });

  it('writes column widths, row heights, merges and a sheet rename', async () => {
    const original = fixture('styles.xlsx');
    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    const sheet = current.sheets[current.sheetOrder[0]];
    sheet.name = 'Renamed';
    (sheet.columnData as Record<number, { w: number }>)[1] = { w: 215 };
    (sheet.rowData as Record<number, { h: number }>)[3] = { h: 40 };
    sheet.mergeData = [{ startRow: 9, startColumn: 0, endRow: 10, endColumn: 1 }]; // A7:C7 unmerged, A10:B11 merged

    const reread = (await workbookToUniver(await univerToWorkbook(snapshot, current, original))).snapshot;
    const out = reread.sheets[reread.sheetOrder[0]];
    expect(out.name).toBe('Renamed');
    expect((out.columnData as Record<number, { w: number }>)[1].w).toBe(215);
    expect((out.columnData as Record<number, { w: number }>)[0].w).toBe(215); // A: 30 chars, untouched
    expect((out.rowData as Record<number, { h: number }>)[3].h).toBe(40);
    expect(out.mergeData).toEqual([{ startRow: 9, startColumn: 0, endRow: 10, endColumn: 1 }]);
    expect(out.freeze).toMatchObject({ xSplit: 1, ySplit: 1 });
  });

  it('carries a cell note over', async () => {
    const source = new ExcelJS.Workbook();
    const sheet = source.addWorksheet('Notes');
    sheet.getCell('A1').value = 5;
    sheet.getCell('A1').note = 'Check this number';
    sheet.getCell('A2').value = 6;
    const original = new Uint8Array(await source.xlsx.writeBuffer()).buffer;

    const { snapshot, readOnlyReason: reason } = await workbookToUniver(original);
    expect(reason).toBeNull();
    const current = clone(snapshot);
    setCell(current, 'A2', { v: 9 });

    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(await univerToWorkbook(snapshot, current, original));
    expect(wb.getWorksheet('Notes')!.getCell('A2').value).toBe(9);
    expect(JSON.stringify(wb.getWorksheet('Notes')!.getCell('A1').note)).toContain('Check this number');
  });

  it('adds, removes and keeps sheets', async () => {
    const original = fixture('multi-sheet.xlsx');
    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    const [dataId, summaryId] = current.sheetOrder;
    delete current.sheets[summaryId];
    current.sheetOrder = [dataId, 'new-sheet'];
    current.sheets['new-sheet'] = { id: 'new-sheet', name: 'Notes', cellData: { 0: { 0: { v: 'hello', t: 1 } } } };

    const reread = (await workbookToUniver(await univerToWorkbook(snapshot, current, original))).snapshot;
    expect(reread.sheetOrder.map((id) => reread.sheets[id].name)).toEqual(['Data', 'Notes']);
    expect(cellAt(reread, 'A1', 1)).toMatchObject({ v: 'hello' });
    expect(cellAt(reread, 'A3', 0)).toMatchObject({ v: 30 });
  });

  it('carries over what the editor does not model: conditional format, validation, defined name', async () => {
    const original = fixture('extras.xlsx');
    const { snapshot, readOnlyReason: reason } = await workbookToUniver(original);
    expect(reason).toBeNull();
    const current = clone(snapshot);
    setCell(current, 'A1', { v: 7 });

    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(await univerToWorkbook(snapshot, current, original));
    const ws = wb.getWorksheet('Extras')!;
    expect(ws.getCell('A1').value).toBe(7);
    expect(ws.getCell('B1').dataValidation).toMatchObject({ type: 'list', formulae: ['"Red,Green"'] });
    const formats = (ws as unknown as { conditionalFormattings: Array<{ ref: string }> }).conditionalFormattings;
    expect(formats.map((f) => f.ref)).toEqual(['A1:A2']);
    expect(wb.definedNames.getRanges('Threshold').ranges).toEqual(['Extras!$A$2']);
    expect(ws.getCell('C1').formula).toBe('Threshold*2');
  });
  it('patches a 50,000-cell sheet: the one edit lands, a formula far from it is intact', async () => {
    const source = new ExcelJS.Workbook();
    const big = source.addWorksheet('Big');
    for (let r = 1; r <= 5000; r++) {
      const row = big.getRow(r);
      for (let c = 1; c <= 9; c++) row.getCell(c).value = r * c;
      row.getCell(10).value = { formula: `SUM(A${r}:I${r})` };
    }
    const original = new Uint8Array(await source.xlsx.writeBuffer()).buffer;

    const { snapshot } = await workbookToUniver(original);
    const current = clone(snapshot);
    setCell(current, 'E2500', { v: 7 });

    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(await univerToWorkbook(snapshot, current, original));
    const out = wb.getWorksheet('Big')!;
    expect(out.getCell('E2500').value).toBe(7);
    expect(out.getCell('E2501').value).toBe(2501 * 5);
    expect(out.getCell('J5000').formula).toBe('SUM(A5000:I5000)');
    expect(out.rowCount).toBe(5000);
  });
});

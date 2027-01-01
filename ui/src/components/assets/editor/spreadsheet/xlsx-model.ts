import ExcelJS from 'exceljs';
import JSZip from 'jszip';
import type { ICellData, IStyleData, IWorkbookData, IWorksheetData } from '@univerjs/presets';

/**
 * The one place that knows both formats: an .xlsx file (through ExcelJS) and a
 * Univer workbook snapshot. Pure — no DOM, no Univer runtime — so the whole
 * mapping is unit-testable.
 *
 * Reading builds a snapshot from the file. Saving does NOT rebuild the file from
 * the snapshot: it reloads the original bytes and writes only what differs
 * between the snapshot the editor opened (`base`) and the one it holds now
 * (`current`). Everything this mapping does not model — comments, conditional
 * formats, validations, defined names, images — is therefore carried over by
 * ExcelJS untouched. Parts ExcelJS itself drops on write (charts, pivots,
 * macros…) make the file read-only instead: see {@link readOnlyReason}.
 */

type Style = IStyleData;
type Sheet = Partial<IWorksheetData>;
type CellMatrix = Record<number, Record<number, ICellData>>;

export interface XlsxImport {
  snapshot: IWorkbookData;
  /** Non-null when saving would lose part of the file; names that part. */
  readOnlyReason: string | null;
}

// ---------------------------------------------------------------------------
// What ExcelJS cannot write back
// ---------------------------------------------------------------------------

/** Zip entry prefixes ExcelJS drops when it writes a workbook, with the name shown to the person. */
const LOSSY_PARTS: Array<[prefix: string, name: string]> = [
  ['xl/charts/', 'charts'],
  ['xl/chartsheets/', 'chart sheets'],
  ['xl/pivotTables/', 'pivot tables'],
  ['xl/pivotCache/', 'pivot tables'],
  ['xl/vbaProject.bin', 'macros'],
  ['xl/slicers/', 'slicers'],
  ['xl/slicerCaches/', 'slicers'],
  ['xl/externalLinks/', 'links to other workbooks'],
  ['xl/embeddings/', 'embedded objects'],
  ['xl/diagrams/', 'SmartArt'],
  ['xl/ctrlProps/', 'form controls'],
  ['xl/activeX/', 'form controls'],
];

/** File names in a zip, read from its central directory (no inflate, no dependency). */
export function listZipEntries(buf: ArrayBuffer): string[] {
  const view = new DataView(buf);
  let eocd = -1;
  for (let i = view.byteLength - 22; i >= Math.max(0, view.byteLength - 22 - 0xffff); i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) return [];
  const count = view.getUint16(eocd + 10, true);
  let offset = view.getUint32(eocd + 16, true);
  const decoder = new TextDecoder();
  const names: string[] = [];
  for (let n = 0; n < count && offset + 46 <= view.byteLength; n++) {
    if (view.getUint32(offset, true) !== 0x02014b50) break;
    const nameLen = view.getUint16(offset + 28, true);
    const extraLen = view.getUint16(offset + 30, true);
    const commentLen = view.getUint16(offset + 32, true);
    names.push(decoder.decode(new Uint8Array(buf, offset + 46, nameLen)));
    offset += 46 + nameLen + extraLen + commentLen;
  }
  return names;
}

/** The parts of this file a save would lose, as one phrase — or null when a save is safe. */
export function readOnlyReason(entryNames: string[]): string | null {
  const found: string[] = [];
  for (const [prefix, name] of LOSSY_PARTS) {
    if (!found.includes(name) && entryNames.some((e) => e.replace(/^\//, '').startsWith(prefix))) found.push(name);
  }
  return found.length ? found.join(', ') : null;
}

// ---------------------------------------------------------------------------
// Colours
// ---------------------------------------------------------------------------

/** Office's default theme, in the order Excel indexes it (lt1, dk1, lt2, dk2, accent1-6). */
const DEFAULT_THEME = [
  'FFFFFF',
  '000000',
  'E7E6E6',
  '44546A',
  '4472C4',
  'ED7D31',
  'A5A5A5',
  'FFC000',
  '5B9BD5',
  '70AD47',
];

/** The workbook's own theme palette, falling back to Office's default. */
function themePalette(wb: ExcelJS.Workbook): string[] {
  const themes = (wb as unknown as { _themes?: Record<string, string> })._themes;
  const xml = themes ? Object.values(themes)[0] : undefined;
  if (typeof xml !== 'string') return DEFAULT_THEME;
  const pick = (tag: string): string | undefined => {
    const m = new RegExp(`<a:${tag}>[\\s\\S]*?(?:val|lastClr)="([0-9A-Fa-f]{6})"[\\s\\S]*?</a:${tag}>`).exec(xml);
    return m?.[1].toUpperCase();
  };
  const order = ['lt1', 'dk1', 'lt2', 'dk2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6'];
  return order.map((tag, i) => pick(tag) ?? DEFAULT_THEME[i]);
}

function tinted(hex: string, tint: number): string {
  const ch = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16);
    const v = tint < 0 ? c * (1 + tint) : c + (255 - c) * tint;
    return Math.round(Math.min(255, Math.max(0, v)))
      .toString(16)
      .padStart(2, '0');
  };
  return (ch(0) + ch(2) + ch(4)).toUpperCase();
}

type XlsxColor = Partial<ExcelJS.Color> & { tint?: number; indexed?: number };

function colorToHex(c: XlsxColor | undefined, palette: string[]): string | undefined {
  if (!c) return undefined;
  if (typeof c.argb === 'string' && c.argb.length >= 6) return '#' + c.argb.slice(-6).toUpperCase();
  if (typeof c.theme === 'number' && palette[c.theme]) {
    return '#' + (c.tint ? tinted(palette[c.theme], c.tint) : palette[c.theme]);
  }
  return undefined;
}

/** A Univer colour (`#rgb`, `#rrggbb` or `rgb(r, g, b)`) as ExcelJS ARGB; undefined when it is not one. */
function hexToArgb(rgb: string | null | undefined | void): string | undefined {
  if (!rgb) return undefined;
  const s = rgb.trim();
  let m = /^#?([0-9a-f]{6})$/i.exec(s);
  if (m) return 'FF' + m[1].toUpperCase();
  m = /^#?([0-9a-f])([0-9a-f])([0-9a-f])$/i.exec(s);
  if (m) return ('FF' + m[1] + m[1] + m[2] + m[2] + m[3] + m[3]).toUpperCase();
  m = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(s);
  if (m)
    return (
      'FF' +
      [m[1], m[2], m[3]]
        .map((n) => Number(n).toString(16).padStart(2, '0'))
        .join('')
        .toUpperCase()
    );
  return undefined;
}

// ---------------------------------------------------------------------------
// Style tables (the numbers are Univer's enums: BorderStyleTypes, HorizontalAlign, VerticalAlign, WrapStrategy)
// ---------------------------------------------------------------------------

const BORDER_TO_UNIVER: Record<string, number> = {
  thin: 1,
  hair: 2,
  dotted: 3,
  dashed: 4,
  dashDot: 5,
  dashDotDot: 6,
  double: 7,
  medium: 8,
  mediumDashed: 9,
  mediumDashDot: 10,
  mediumDashDotDot: 11,
  slantDashDot: 12,
  thick: 13,
};
const BORDER_TO_XLSX = Object.fromEntries(Object.entries(BORDER_TO_UNIVER).map(([k, v]) => [v, k])) as Record<
  number,
  ExcelJS.BorderStyle
>;
const HALIGN_TO_UNIVER: Record<string, number> = { left: 1, center: 2, right: 3, justify: 4 };
const HALIGN_TO_XLSX: Record<number, ExcelJS.Alignment['horizontal']> = {
  1: 'left',
  2: 'center',
  3: 'right',
  4: 'justify',
};
const VALIGN_TO_UNIVER: Record<string, number> = { top: 1, middle: 2, bottom: 3 };
const VALIGN_TO_XLSX: Record<number, ExcelJS.Alignment['vertical']> = { 1: 'top', 2: 'middle', 3: 'bottom' };
const WRAP = 3; // WrapStrategy.WRAP
const BOOLEAN = 3; // CellValueType.BOOLEAN
const SIDES = [
  ['top', 't'],
  ['bottom', 'b'],
  ['left', 'l'],
  ['right', 'r'],
] as const;

// Excel column width is in characters of the default font; Univer's is pixels.
const widthToPx = (w: number) => Math.round(w * 7 + 5);
const pxToWidth = (px: number) => Math.round(((px - 5) / 7) * 100) / 100;
// Excel row height is in points.
const heightToPx = (h: number) => Math.round((h * 4) / 3);
const pxToHeight = (px: number) => Math.round(px * 0.75 * 100) / 100;

const EXCEL_EPOCH_OFFSET_DAYS = 25569; // 1970-01-01 as an Excel serial date
const MS_PER_DAY = 86_400_000;

// ---------------------------------------------------------------------------
// .xlsx → snapshot
// ---------------------------------------------------------------------------

function cellStyle(cell: ExcelJS.Cell, palette: string[]): Style {
  const s: Style = {};
  const font = cell.font;
  if (font) {
    if (font.name) s.ff = font.name;
    if (font.size) s.fs = font.size;
    if (font.bold) s.bl = 1;
    if (font.italic) s.it = 1;
    if (font.underline && font.underline !== 'none') s.ul = { s: 1 };
    if (font.strike) s.st = { s: 1 };
    const cl = colorToHex(font.color as XlsxColor, palette);
    if (cl) s.cl = { rgb: cl };
  }
  const fill = cell.fill;
  if (fill && fill.type === 'pattern' && fill.pattern === 'solid') {
    const bg = colorToHex(fill.fgColor as XlsxColor, palette);
    if (bg) s.bg = { rgb: bg };
  }
  const border = cell.border;
  if (border) {
    const bd: NonNullable<Style['bd']> = {};
    for (const [side, key] of SIDES) {
      const edge = border[side];
      if (edge?.style) {
        bd[key] = {
          s: BORDER_TO_UNIVER[edge.style] ?? 1,
          cl: { rgb: colorToHex(edge.color as XlsxColor, palette) ?? '#000000' },
        };
      }
    }
    if (Object.keys(bd).length) s.bd = bd;
  }
  const align = cell.alignment;
  if (align) {
    if (align.horizontal && HALIGN_TO_UNIVER[align.horizontal]) s.ht = HALIGN_TO_UNIVER[align.horizontal];
    if (align.vertical && VALIGN_TO_UNIVER[align.vertical]) s.vt = VALIGN_TO_UNIVER[align.vertical];
    if (align.wrapText) s.tb = WRAP;
  }
  if (cell.numFmt && cell.numFmt !== 'General') s.n = { pattern: cell.numFmt };
  return s;
}

function scalar(value: unknown): string | number | boolean | undefined {
  if (value == null) return undefined;
  if (value instanceof Date) return value.getTime() / MS_PER_DAY + EXCEL_EPOCH_OFFSET_DAYS;
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return value;
  if (typeof value === 'object') {
    const o = value as Record<string, unknown>;
    if (Array.isArray(o.richText)) return (o.richText as Array<{ text?: string }>).map((r) => r.text ?? '').join('');
    if (typeof o.text === 'string') return o.text; // hyperlink
    if (typeof o.error === 'string') return o.error;
  }
  return undefined;
}

function cellContent(cell: ExcelJS.Cell): ICellData {
  const d: ICellData = {};
  const raw = cell.value as unknown;
  let v: string | number | boolean | undefined;
  if (raw && typeof raw === 'object' && ('formula' in raw || 'sharedFormula' in raw)) {
    const formula = cell.formula;
    if (formula) d.f = '=' + formula;
    v = scalar((raw as { result?: unknown }).result);
  } else {
    v = scalar(raw);
  }
  if (typeof v === 'number') {
    d.v = v;
    d.t = 2;
  } else if (typeof v === 'boolean') {
    d.v = v ? 1 : 0;
    d.t = 3;
  } else if (typeof v === 'string') {
    d.v = v;
    d.t = 1;
  }
  return d;
}

/** Shown as the read-only reason when the file only opened after {@link stripSheetAttachments}. */
export const UNREADABLE_PARTS = 'drawings or comments this editor cannot write back';

/**
 * The same workbook without what hangs off its sheets (drawings, comments, tables, links): the
 * cells and their styles are all that is left. ExcelJS throws on some valid files — openpyxl
 * writes comment and drawing parts under names and absolute targets it does not resolve — and
 * a file that cannot be opened at all is worse than one opened read-only.
 */
async function stripSheetAttachments(buf: ArrayBuffer): Promise<ArrayBuffer> {
  const zip = await JSZip.loadAsync(buf);
  for (const name of Object.keys(zip.files)) {
    if (/^xl\/(worksheets\/_rels|drawings|comments|tables)\//.test(name) || /^xl\/comments\d*\.xml$/.test(name)) {
      zip.remove(name);
    } else if (/^xl\/worksheets\/[^/]+\.xml$/.test(name)) {
      const xml = await zip.file(name)!.async('string');
      const cleaned = xml
        .replace(/<(drawing|legacyDrawing|legacyDrawingHF|picture)\b[^>]*\/>/g, '')
        .replace(/<(hyperlinks|tableParts)\b[^>]*>[\s\S]*?<\/\1>/g, '');
      zip.file(name, cleaned);
    }
  }
  return zip.generateAsync({ type: 'arraybuffer' });
}

async function loadWorkbook(buf: ArrayBuffer): Promise<{ wb: ExcelJS.Workbook; stripped: boolean }> {
  try {
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(buf);
    return { wb, stripped: false };
  } catch {
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(await stripSheetAttachments(buf));
    return { wb, stripped: true };
  }
}

/** Parse .xlsx bytes into the snapshot Univer opens, and say whether saving it back is safe. */
export async function workbookToUniver(buf: ArrayBuffer): Promise<XlsxImport> {
  const { wb, stripped } = await loadWorkbook(buf);
  const palette = themePalette(wb);

  const styles: Record<string, Style> = {};
  const styleIds = new Map<string, string>();
  const styleIdOf = new WeakMap<object, string | null>();
  const sheets: Record<string, Sheet> = {};
  const sheetOrder: string[] = [];

  wb.eachSheet((ws) => {
    const id = `sheet-${ws.id}`;
    sheetOrder.push(id);

    const cellData: CellMatrix = {};
    const rowData: Record<number, { h: number }> = {};
    ws.eachRow({ includeEmpty: false }, (row, r) => {
      if (row.height) rowData[r - 1] = { h: heightToPx(row.height) };
      // includeEmpty: an empty cell can still carry a fill or a border.
      row.eachCell({ includeEmpty: true }, (cell, c) => {
        if (cell.isMerged && cell.master !== cell) return; // only the anchor of a merge carries the value
        const d = cellContent(cell);
        // ExcelJS shares one style object between the cells of a format: map each once.
        let sid = styleIdOf.get(cell.style);
        if (sid === undefined) {
          const st = cellStyle(cell, palette);
          const key = JSON.stringify(st);
          sid = key === '{}' ? null : (styleIds.get(key) ?? `s${styleIds.size}`);
          if (sid !== null && !styleIds.has(key)) {
            styleIds.set(key, sid);
            styles[sid] = st;
          }
          styleIdOf.set(cell.style, sid);
        }
        if (sid !== null) d.s = sid;
        if (d.v === undefined && d.f === undefined && d.s === undefined) return;
        (cellData[r - 1] ??= {})[c - 1] = d;
      });
    });

    const columnData: Record<number, { w: number }> = {};
    (ws.columns ?? []).forEach((col, i) => {
      if (col?.width) columnData[i] = { w: widthToPx(col.width) };
    });

    const merges = (ws.model as unknown as { merges?: string[] }).merges ?? [];
    const mergeData = merges.map((ref) => {
      const [a, b] = ref.split(':');
      const from = ws.getCell(a);
      const to = ws.getCell(b ?? a);
      return {
        startRow: Number(from.row) - 1,
        startColumn: Number(from.col) - 1,
        endRow: Number(to.row) - 1,
        endColumn: Number(to.col) - 1,
      };
    });

    const sheet: Sheet = {
      id,
      name: ws.name,
      cellData,
      columnData,
      rowData,
      mergeData,
      rowCount: Math.max(ws.rowCount + 50, 100),
      columnCount: Math.max(ws.columnCount + 10, 26),
    };
    const view = ws.views?.[0];
    if (view && view.state === 'frozen') {
      const xSplit = view.xSplit ?? 0;
      const ySplit = view.ySplit ?? 0;
      sheet.freeze = { xSplit, ySplit, startRow: ySplit > 0 ? ySplit : -1, startColumn: xSplit > 0 ? xSplit : -1 };
    }
    if (ws.state === 'hidden' || ws.state === 'veryHidden') sheet.hidden = 1;
    sheets[id] = sheet;
  });

  const snapshot = {
    id: 'workbook',
    name: 'workbook',
    appVersion: '1.6.3',
    locale: 'enUS',
    styles,
    sheetOrder,
    sheets,
  } as unknown as IWorkbookData;
  const lossy = readOnlyReason(listZipEntries(buf));
  return { snapshot, readOnlyReason: lossy ?? (stripped ? UNREADABLE_PARTS : null) };
}

// ---------------------------------------------------------------------------
// snapshot → .xlsx (patch of the original)
// ---------------------------------------------------------------------------

function resolveStyle(snapshot: IWorkbookData, cell: ICellData | undefined): Style {
  const s = cell?.s;
  if (!s) return {};
  if (typeof s === 'string') return (snapshot.styles?.[s] as Style | undefined) ?? {};
  return s;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** What the person sees in the cell, minus the computed result of a formula (that is not an edit). */
function contentKey(cell: ICellData | undefined): string {
  if (!cell) return '';
  if (cell.f) return 'f:' + cell.f;
  if (cell.v === undefined || cell.v === null || cell.v === '') return '';
  return `${Number(cell.t) === BOOLEAN ? 'b' : typeof cell.v}:${String(cell.v)}`;
}

function writeContent(target: ExcelJS.Cell, cell: ICellData | undefined): void {
  if (!cell || (cell.f == null && (cell.v === undefined || cell.v === null || cell.v === ''))) {
    target.value = null;
    return;
  }
  const v = Number(cell.t) === BOOLEAN ? Boolean(cell.v) : (cell.v as string | number | boolean | undefined | null);
  if (cell.f) {
    const formula = cell.f.replace(/^=/, '');
    target.value = (v === undefined || v === null ? { formula } : { formula, result: v }) as ExcelJS.CellValue;
    return;
  }
  target.value = v as ExcelJS.CellValue;
}

function writeStyle(target: ExcelJS.Cell, before: Style, after: Style): void {
  if (same(before, after)) return;
  // A style object of its own: ExcelJS shares one between every cell read with the same format.
  target.style = { ...target.style };

  const fontKeys = ['ff', 'fs', 'bl', 'it', 'ul', 'st', 'cl'] as const;
  if (fontKeys.some((k) => !same(before[k], after[k]))) {
    const font: Partial<ExcelJS.Font> = { ...(target.font ?? {}) };
    if (after.ff) font.name = after.ff;
    if (after.fs) font.size = after.fs;
    font.bold = Number(after.bl) === 1;
    font.italic = Number(after.it) === 1;
    font.underline = Number(after.ul?.s) === 1;
    font.strike = Number(after.st?.s) === 1;
    if (!same(before.cl, after.cl)) {
      const argb = hexToArgb(after.cl?.rgb);
      if (argb) font.color = { argb };
      else delete font.color;
    }
    target.font = font;
  }

  if (!same(before.bg, after.bg)) {
    const argb = hexToArgb(after.bg?.rgb);
    target.fill = argb
      ? { type: 'pattern', pattern: 'solid', fgColor: { argb } }
      : { type: 'pattern', pattern: 'none' };
  }

  if (!same(before.bd, after.bd)) {
    const border: Partial<ExcelJS.Borders> = { ...(target.border ?? {}) };
    for (const [side, key] of SIDES) {
      if (same(before.bd?.[key], after.bd?.[key])) continue;
      const edge = after.bd?.[key];
      if (edge && edge.s) {
        border[side] = {
          style: BORDER_TO_XLSX[edge.s] ?? 'thin',
          color: { argb: hexToArgb(edge.cl?.rgb) ?? 'FF000000' },
        };
      } else {
        delete border[side];
      }
    }
    target.border = border;
  }

  if (!same(before.ht, after.ht) || !same(before.vt, after.vt) || !same(before.tb, after.tb)) {
    const alignment: Partial<ExcelJS.Alignment> = { ...(target.alignment ?? {}) };
    if (after.ht && HALIGN_TO_XLSX[after.ht]) alignment.horizontal = HALIGN_TO_XLSX[after.ht];
    else delete alignment.horizontal;
    if (after.vt && VALIGN_TO_XLSX[after.vt]) alignment.vertical = VALIGN_TO_XLSX[after.vt];
    else delete alignment.vertical;
    alignment.wrapText = Number(after.tb) === WRAP;
    target.alignment = alignment;
  }

  if (!same(before.n, after.n)) target.numFmt = after.n?.pattern ?? 'General';
}

const rangeRef = (m: { startRow: number; startColumn: number; endRow: number; endColumn: number }) =>
  [m.startRow + 1, m.startColumn + 1, m.endRow + 1, m.endColumn + 1] as const;
const rangeKey = (m: { startRow: number; startColumn: number; endRow: number; endColumn: number }) =>
  rangeRef(m).join(',');

/** A shared formula's clones point at a master cell; rewriting one breaks the rest, so expand them all first. */
function expandSharedFormulas(ws: ExcelJS.Worksheet): void {
  const clones: Array<{ cell: ExcelJS.Cell; formula: string; result: unknown }> = [];
  ws.eachRow({ includeEmpty: false }, (row) => {
    row.eachCell({ includeEmpty: false }, (cell) => {
      const raw = cell.value as unknown;
      if (raw && typeof raw === 'object' && 'sharedFormula' in raw && cell.formula) {
        clones.push({ cell, formula: cell.formula, result: (raw as { result?: unknown }).result });
      }
    });
  });
  for (const { cell, formula, result } of clones) {
    cell.value = (result === undefined ? { formula } : { formula, result }) as ExcelJS.CellValue;
  }
}

/** One cell that differs between the snapshot the editor opened and the one it holds now. */
interface CellChange {
  r: number;
  c: number;
  now: ICellData | undefined;
  /** Its value or formula differs, or (when not `edited`) only its formula's computed result. */
  contentChanged: boolean;
  /** A person changed it: content or style. A recalculated result alone is not an edit. */
  edited: boolean;
  wasStyle: Style;
  nowStyle: Style;
}

/** Every cell of a sheet a save has to write. The one definition of "changed", for `hasEdits` and the patch. */
function* changedCells(
  base: IWorkbookData,
  baseSheet: Sheet,
  current: IWorkbookData,
  sheet: Sheet,
): Generator<CellChange> {
  const before = (baseSheet.cellData ?? {}) as CellMatrix;
  const after = (sheet.cellData ?? {}) as CellMatrix;
  // Most cells share a handful of style ids: compare each pair of ids once.
  const sameById = new Map<string, boolean>();
  for (const r of new Set([...Object.keys(before), ...Object.keys(after)].map(Number))) {
    for (const c of new Set([...Object.keys(before[r] ?? {}), ...Object.keys(after[r] ?? {})].map(Number))) {
      const was = before[r]?.[c];
      const now = after[r]?.[c];
      const wasStyle = resolveStyle(base, was);
      const nowStyle = resolveStyle(current, now);
      let styleSame: boolean;
      if (typeof was?.s === 'string' && typeof now?.s === 'string') {
        const pair = `${was.s}|${now.s}`;
        styleSame = sameById.get(pair) ?? same(wasStyle, nowStyle);
        sameById.set(pair, styleSame);
      } else {
        styleSame = same(wasStyle, nowStyle);
      }
      const edited = contentKey(was) !== contentKey(now);
      const resultChanged = !edited && Boolean(now?.f) && !same(was?.v, now?.v);
      if (!edited && !resultChanged && styleSame) continue;
      yield { r, c, now, contentChanged: edited || resultChanged, edited: edited || !styleSame, wasStyle, nowStyle };
    }
  }
}

/** Write each width or height that changed (`key` is `w` for columns, `h` for rows). */
function patchSizes<K extends 'w' | 'h'>(
  before: unknown,
  after: unknown,
  key: K,
  apply: (index: number, px: number) => void,
): void {
  const was = (before ?? {}) as Record<number, Partial<Record<K, number>>>;
  const now = (after ?? {}) as Record<number, Partial<Record<K, number>>>;
  for (const index of new Set([...Object.keys(was), ...Object.keys(now)].map(Number))) {
    const px = now[index]?.[key];
    if (px !== was[index]?.[key] && typeof px === 'number') apply(index, px);
  }
}

function patchSheet(
  ws: ExcelJS.Worksheet,
  base: IWorkbookData,
  baseSheet: Sheet,
  current: IWorkbookData,
  sheet: Sheet,
): void {
  if (sheet.name && ws.name !== sheet.name) ws.name = sheet.name;

  let sharedExpanded = false;
  for (const change of changedCells(base, baseSheet, current, sheet)) {
    if (!sharedExpanded) {
      expandSharedFormulas(ws);
      sharedExpanded = true;
    }
    const target = ws.getCell(change.r + 1, change.c + 1);
    if (change.contentChanged) writeContent(target, change.now);
    writeStyle(target, change.wasStyle, change.nowStyle);
  }

  patchSizes(baseSheet.columnData, sheet.columnData, 'w', (i, px) => (ws.getColumn(i + 1).width = pxToWidth(px)));
  patchSizes(baseSheet.rowData, sheet.rowData, 'h', (i, px) => (ws.getRow(i + 1).height = pxToHeight(px)));

  const mergedBefore = new Map((baseSheet.mergeData ?? []).map((m) => [rangeKey(m), m]));
  const mergedAfter = new Map((sheet.mergeData ?? []).map((m) => [rangeKey(m), m]));
  for (const [key, m] of mergedBefore) if (!mergedAfter.has(key)) ws.unMergeCells(...rangeRef(m));
  for (const [key, m] of mergedAfter) if (!mergedBefore.has(key)) ws.mergeCells(...rangeRef(m));

  const freezeBefore = baseSheet.freeze;
  const freezeAfter = sheet.freeze;
  if (
    !same([freezeBefore?.xSplit ?? 0, freezeBefore?.ySplit ?? 0], [freezeAfter?.xSplit ?? 0, freezeAfter?.ySplit ?? 0])
  ) {
    const xSplit = freezeAfter?.xSplit ?? 0;
    const ySplit = freezeAfter?.ySplit ?? 0;
    const view = { ...(ws.views?.[0] ?? {}) } as Record<string, unknown>;
    ws.views = [
      (xSplit || ySplit
        ? { ...view, state: 'frozen', xSplit, ySplit }
        : { ...view, state: 'normal' }) as ExcelJS.WorksheetView,
    ];
  }
}

/** True when `current` holds an edit a save would write (a recalculated formula result alone is not one). */
export function hasEdits(base: IWorkbookData, current: IWorkbookData): boolean {
  if (!same(base.sheetOrder, current.sheetOrder)) return true;
  for (const id of current.sheetOrder) {
    const a = base.sheets[id];
    const b = current.sheets[id];
    if (!a || !b || a.name !== b.name) return true;
    if (!same(a.mergeData ?? [], b.mergeData ?? []) || !same(a.columnData ?? {}, b.columnData ?? {})) return true;
    if (!same(a.rowData ?? {}, b.rowData ?? {})) return true;
    for (const change of changedCells(base, a, current, b)) if (change.edited) return true;
  }
  return false;
}

/**
 * The original file with the difference between `base` and `current` written into it.
 * `base` must be the snapshot of the same workbook: what the editor held when it read or wrote these bytes.
 */
export async function univerToWorkbook(
  base: IWorkbookData,
  current: IWorkbookData,
  original: ArrayBuffer,
): Promise<ArrayBuffer> {
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(original);
  // By position: a sheet added in the editor has an id of its own, which the file does not hold.
  const byKey = new Map(wb.worksheets.map((ws, i) => [base.sheetOrder[i], ws]));

  for (const id of base.sheetOrder) {
    if (!current.sheets[id]) {
      const gone = byKey.get(id);
      if (gone) wb.removeWorksheet(gone.id);
    }
  }
  const empty: Sheet = {};
  current.sheetOrder.forEach((id, index) => {
    const sheet = current.sheets[id];
    if (!sheet) return;
    const existing = byKey.get(id);
    const ws = existing ?? wb.addWorksheet(sheet.name ?? `Sheet${index + 1}`);
    patchSheet(ws, base, existing ? (base.sheets[id] ?? empty) : empty, current, sheet);
    (ws as unknown as { orderNo: number }).orderNo = index;
  });

  const out = await wb.xlsx.writeBuffer();
  // In Node this is a Buffer, a view into a shared pool: copy it into a buffer of its own.
  return out instanceof ArrayBuffer ? out : new Uint8Array(out as Uint8Array).buffer;
}

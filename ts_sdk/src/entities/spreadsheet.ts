import { APIEntity, registerEntity } from '../APIEntity';
import { DockPointerData } from '../models/DockPointer';

/**
 * Spreadsheet entity — a flat tabular file (`.csv` or `.xlsx`) backed by a
 * SpreadsheetRecord on disk, discovered anywhere in a project (like markdown).
 *
 * `asset_ref` is the file itself. The grid editor reads it: CSV is editable and
 * saved back through the plain-text FS write path; XLSX opens in the workbook
 * editor (Univer over ExcelJS) and is saved back into the file — read-only only when
 * a save would lose part of it. `format` ("csv" | "xlsx") drives that branch.
 */
@registerEntity
export class Spreadsheet extends APIEntity<Spreadsheet> {
  static type: string = 'spreadsheet';
  static override icon = 'Table';

  title: string = '';
  description: string = '';
  asset_ref?: string;
  /** "csv" | "xlsx" — the on-disk format; picks the CSV grid or the workbook editor. */
  format?: string;
  num_rows?: number;
  num_cols?: number;
  /** XLSX workbook sheet names (empty for CSV). */
  sheet_names?: string[];

  constructor(entity: Partial<Spreadsheet> = {}) {
    super(entity);
    this.title = entity.title ?? '';
    this.description = entity.description ?? '';
    this.asset_ref = entity.asset_ref;
    this.format = entity.format;
    this.num_rows = entity.num_rows;
    this.num_cols = entity.num_cols;
    this.sheet_names = entity.sheet_names ?? [];
  }

  /** Default open target: the spreadsheet grid editor (URL-first target). */
  override get dockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? this.defaultDockPointer;
  }

  override get editorDockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? super.editorDockPointer;
  }

}

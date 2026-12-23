/**
 * Everything heavy the .xlsx editor needs — Univer (grid UI + formula engine), its
 * stylesheet, and the ExcelJS-backed model. Imported ONLY through `import()` from
 * `UniverXlsxEditor`, so opening a CSV (or anything else) never downloads it.
 */
import { UniverSheetsCorePreset } from '@univerjs/preset-sheets-core';
import SheetsCoreEnUS from '@univerjs/preset-sheets-core/locales/en-US';
import { CommandType, createUniver, LocaleType, type IWorkbookData } from '@univerjs/presets';
import '@univerjs/preset-sheets-core/lib/index.css';

export { hasEdits, univerToWorkbook, workbookToUniver } from './xlsx-model';

/** Sheet commands that only move the view — the ones a read-only workbook still runs. */
const VIEW_COMMAND = /^sheet\.command\.(scroll|set-scroll|set-zoom|change-zoom|set-worksheet-activate|copy)/;

export interface MountedWorkbook {
  /** The workbook as Univer holds it now. */
  snapshot(): IWorkbookData;
  setDarkMode(dark: boolean): void;
  dispose(): void;
}

export interface MountOptions {
  container: HTMLElement;
  data: IWorkbookData;
  darkMode: boolean;
  readOnly: boolean;
  /** Called on every change to the sheets' data (a value, a style, a width, a sheet…). */
  onEdit: () => void;
}

export function mountWorkbook({ container, data, darkMode, readOnly, onEdit }: MountOptions): MountedWorkbook {
  const { univer, univerAPI } = createUniver({
    locale: LocaleType.EN_US,
    locales: { [LocaleType.EN_US]: SheetsCoreEnUS },
    darkMode,
    presets: [UniverSheetsCorePreset({ container, toolbar: !readOnly, contextMenu: !readOnly })],
  });
  const workbook = univerAPI.createWorkbook(data);
  const subscriptions: Array<{ dispose(): void }> = [];
  if (readOnly) {
    // Read-only is enforced here, by refusing every command that changes a sheet: Univer's own
    // `setEditable(false)` greys the toolbar out but still lets a person type into a cell.
    subscriptions.push(
      univerAPI.addEvent(univerAPI.Event.BeforeCommandExecute, (event) => {
        if (
          event.type === CommandType.COMMAND &&
          event.id.startsWith('sheet.command.') &&
          !VIEW_COMMAND.test(event.id)
        ) {
          event.cancel = true;
        }
      }),
      univerAPI.addEvent(univerAPI.Event.BeforeSheetEditStart, (event) => {
        event.cancel = true;
      }),
    );
  } else {
    // Sheet mutations only: the cell editor's own document (`doc.mutation.*`) changes nothing a
    // save would write. Nor does a recalculation — the formula engine writes its results through
    // the same `set-range-values` mutation a person's edit uses, marked `fromFormula`.
    subscriptions.push(
      univerAPI.addEvent(univerAPI.Event.CommandExecuted, (event) => {
        if (event.type !== CommandType.MUTATION || !event.id.startsWith('sheet.mutation.')) return;
        if ((event.options as { fromFormula?: boolean } | undefined)?.fromFormula) return;
        onEdit();
      }),
    );
  }

  return {
    snapshot: () => workbook.save(),
    setDarkMode: (dark) => univerAPI.toggleDarkMode(dark),
    dispose: () => {
      subscriptions.forEach((s) => s.dispose());
      // Not `univerAPI.dispose()`: that ends only the API object, and the grid lives on in the container.
      univer.dispose();
    },
  };
}

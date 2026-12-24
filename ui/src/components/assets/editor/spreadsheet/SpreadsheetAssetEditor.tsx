import { useCallback, useMemo, useRef, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import type { FSRef, Spreadsheet } from '@sdk';
import { AssetEditorHeader } from '../AssetEditorHeader';
import { FileConflictNotice } from '../file-conflict';
import { Badge } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { entityReloadKey } from '@src/utils/entity-reload-key';
import { CsvGrid } from './CsvGrid';
import { UniverXlsxEditor, type UniverXlsxEditorHandle } from './UniverXlsxEditor';

interface SpreadsheetAssetEditorProps {
  /** FSRef to the .csv/.xlsx file. */
  fsRef: FSRef;
  /** Resolved backing entity (from EntityResolutionGate). */
  spreadsheet: Spreadsheet;
}

function fmtOf(spreadsheet: Spreadsheet, path: string): 'csv' | 'xlsx' {
  const declared = (spreadsheet.format || '').toLowerCase();
  if (declared === 'xlsx' || declared === 'csv') return declared;
  return path.toLowerCase().endsWith('.xlsx') ? 'xlsx' : 'csv';
}

/**
 * Spreadsheet editor. CSV is a plain grid, autosaved through the text FS path. XLSX
 * opens as Excel shows it and is saved back into the file on demand (Save / Cmd-S);
 * a workbook holding something a save would lose opens read-only, with a badge
 * naming it. Both re-read on an out-of-band change via the entity's `updated_date`
 * → `reloadKey`, so an agent editing the file in a vibe session refreshes the grid
 * (unsaved local edits are held until saved).
 */
export function SpreadsheetAssetEditor({ fsRef, spreadsheet }: SpreadsheetAssetEditorProps) {
  const { t } = useLingui();
  const path = fsRef.path;
  const format = fmtOf(spreadsheet, path);
  const reloadKey = entityReloadKey((spreadsheet as { updated_date?: unknown }).updated_date);
  const [dirty, setDirty] = useState(false);
  const markSpreadsheetEdited = useCallback(() => spreadsheet.markEdit(), [spreadsheet]);

  const { fileName, dirPath } = useMemo(() => {
    const idx = path.lastIndexOf('/');
    return {
      fileName: idx >= 0 ? path.slice(idx + 1) : path,
      dirPath: idx > 0 ? path.slice(0, idx) : '',
    };
  }, [path]);

  const onOpenExternal = useCallback(() => {
    void fsRef.open();
  }, [fsRef]);
  const onRevealInFinder = useCallback(() => {
    void fsRef.open({ select: true });
  }, [fsRef]);

  const xlsxRef = useRef<UniverXlsxEditorHandle | null>(null);
  const [readOnlyReason, setReadOnlyReason] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const onSave = useCallback(() => {
    void xlsxRef.current?.save();
  }, []);

  const xlsxActions =
    format !== 'xlsx' ? null : readOnlyReason ? (
      <Badge
        variant="secondary"
        className="px-1.5 text-[11px] font-medium"
        title={t`This workbook contains ${readOnlyReason}, which would be lost on save. Edit it in a spreadsheet app.`}
        data-testid="xlsx-readonly-badge"
      >
        <Trans>Read-only</Trans>
      </Badge>
    ) : (
      <>
        {saveError && (
          <span className="max-w-64 truncate text-xs text-destructive" title={saveError} data-testid="xlsx-save-error">
            <Trans>Save failed: {saveError}</Trans>
          </span>
        )}
        <Button
          variant="ghost"
          size="sm"
          className="h-6 flex-shrink-0 px-2"
          onClick={onSave}
          disabled={!dirty}
          data-testid="xlsx-save"
        >
          <Trans>Save</Trans>
        </Button>
      </>
    );

  return (
    <div className="flex h-full w-full flex-col">
      <AssetEditorHeader
        fileName={fileName}
        dirPath={dirPath}
        sourcePath={path}
        dirty={dirty}
        onOpenExternal={onOpenExternal}
        onRevealInFinder={onRevealInFinder}
        actions={xlsxActions}
      />
      {conflict && (
        <FileConflictNotice
          onDiscard={() => xlsxRef.current?.discard()}
          onOverwrite={() => void xlsxRef.current?.save(true)}
        />
      )}
      <div className="min-h-0 flex-1">
        {format === 'csv' ? (
          <CsvGrid fsRef={fsRef} reloadKey={reloadKey} onDirtyChange={setDirty} onUserEdit={markSpreadsheetEdited} />
        ) : (
          <UniverXlsxEditor
            ref={xlsxRef}
            fsRef={fsRef}
            reloadKey={reloadKey}
            onDirtyChange={setDirty}
            onUserEdit={markSpreadsheetEdited}
            onReadOnlyReason={setReadOnlyReason}
            onSaveError={setSaveError}
            onConflict={setConflict}
          />
        )}
      </div>
    </div>
  );
}

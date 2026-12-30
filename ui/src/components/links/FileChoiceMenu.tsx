import type { FileChoice } from '@sdk';
import { t } from '@lingui/core/macro';
import { forwardRef, useImperativeHandle, useState } from 'react';
import { basename, normalizePath } from '@src/components/asset-manager/asset-row-helpers';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';

/** Rows shown before "More…". */
const FIRST = 10;

export interface FileChoiceHandle {
  /** Lists `files` at a point; resolves to the picked one, or null when the list is closed. */
  ask: (files: FileChoice[], x: number, y: number) => Promise<FileChoice | null>;
}

/** Which of the files a clicked name fits. Owns its state, so asking re-renders only this. */
export const FileChoiceMenu = forwardRef<FileChoiceHandle>(function FileChoiceMenu(_props, ref) {
  const [state, setState] = useState<{
    files: FileChoice[];
    x: number;
    y: number;
    resolve: (picked: FileChoice | null) => void;
  } | null>(null);
  const [all, setAll] = useState(false);
  useImperativeHandle(
    ref,
    () => ({
      ask: (files, x, y) =>
        new Promise((resolve) => {
          setAll(false);
          setState({ files, x, y, resolve });
        }),
    }),
    [],
  );

  if (!state) return null;
  const { files, x, y, resolve } = state;
  const name = basename(normalizePath(files[0].path));
  const rows = all ? files : files.slice(0, FIRST);
  // A promise settles once, so the close that follows a pick leaves its answer standing.
  const answer = (picked: FileChoice | null) => {
    resolve(picked);
    setState(null);
  };
  return (
    <DropdownMenu open modal={false} onOpenChange={(open) => !open && answer(null)}>
      <DropdownMenuTrigger asChild>
        <span aria-hidden style={{ position: 'fixed', left: x, top: y, width: 0, height: 0 }} />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-w-lg" data-testid="file-choice-menu">
        <DropdownMenuLabel className="truncate text-xs font-normal text-muted-foreground">
          {t`${files.length} files named ${name}`}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {rows.map((file) => (
          <DropdownMenuItem key={file.path} title={file.path} onSelect={() => answer(file)} data-testid="file-choice">
            <span dir="ltr" className="truncate">
              {file.folder}
            </span>
          </DropdownMenuItem>
        ))}
        {rows.length < files.length && (
          <DropdownMenuItem
            className="text-muted-foreground"
            onSelect={(event) => {
              event.preventDefault(); // the list stays open
              setAll(true);
            }}
            data-testid="file-choice-more"
          >
            {t`More… (${files.length - rows.length})`}
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
});

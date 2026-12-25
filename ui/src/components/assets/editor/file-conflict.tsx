import { Trans } from '@lingui/react/macro';
import type { FSRef } from '@sdk';
import { Button } from '@src/components/ui/button';
import { errorStatus } from '@src/lib/error-message';

export async function readBytes(file: FSRef): Promise<Uint8Array<ArrayBuffer>> {
  return new Uint8Array(await (await file.readBlob()).arrayBuffer());
}

export function sameBytes(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

/** Whether someone else wrote the file since we last read or wrote it. A deleted file has nothing to lose. */
export async function changedOnDisk(file: FSRef, known: Uint8Array | null): Promise<boolean> {
  try {
    const now = await readBytes(file);
    return !known || !sameBytes(known, now);
  } catch (err) {
    if (errorStatus(err) === 404) return false;
    throw err;
  }
}

/** Over an editor whose save was held back: the person decides which version stays. */
export function FileConflictNotice({ onDiscard, onOverwrite }: { onDiscard: () => void; onOverwrite: () => void }) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 border-b border-destructive bg-destructive/10 px-3 py-2 text-sm"
      data-testid="file-conflict"
    >
      <span>
        <Trans>File changed outside this editor. Your edits are preserved.</Trans>
      </span>
      <Button variant="outline" size="sm" onClick={onDiscard} data-testid="file-conflict-discard">
        <Trans>Discard edits and reload</Trans>
      </Button>
      <Button variant="outline" size="sm" onClick={onOverwrite} data-testid="file-conflict-overwrite">
        <Trans>Overwrite</Trans>
      </Button>
    </div>
  );
}

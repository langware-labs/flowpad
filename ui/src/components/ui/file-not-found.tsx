import { Trans } from '@lingui/react/macro';
import { FileX } from 'lucide-react';

/** What a viewer shows for a file that is gone, e.g. in a tab that outlived it. */
export function FileNotFound({ path, testId }: { path: string; testId: string }) {
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-muted-foreground"
      data-testid={testId}
    >
      <FileX className="h-8 w-8" />
      <p className="text-sm font-medium text-foreground">
        <Trans>File not found</Trans>
      </p>
      <p className="max-w-md break-all text-xs">{path}</p>
    </div>
  );
}

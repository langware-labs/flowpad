import { Trans } from '@lingui/react/macro';
import { credentialsService, type CredentialFileRefused } from '@sdk';
import { useRefreshCredentials } from '@src/components/credentials/use-credentials';
import { Button } from '@src/components/ui/button';
import React, { useState } from 'react';

/** Credential files that are not read because they are written an older way: one row each, with the
 *  Rewrite that writes the file as it is written today (or moves a sign-in out of the Credentials). */
export const RefusedFiles: React.FC<{ refused: CredentialFileRefused[]; projectId: string | null }> = ({
  refused,
  projectId,
}) => {
  const refresh = useRefreshCredentials();
  const [busy, setBusy] = useState('');
  const [failed, setFailed] = useState<Record<string, string>>({});

  const rewrite = async (file: CredentialFileRefused) => {
    setBusy(file.path);
    try {
      await credentialsService.rewrite(file.name, file.scope === 'project' ? projectId : null);
      await refresh();
    } catch (e) {
      setFailed((was) => ({ ...was, [file.path]: e instanceof Error ? e.message : String(e) }));
    } finally {
      setBusy('');
    }
  };

  if (!refused.length) return null;
  return (
    <ul className="mb-4 space-y-2" data-testid="credential-files-refused">
      {refused.map((file) => (
        <li
          key={file.path}
          className="flex items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm"
          data-testid={`credential-file-refused-${file.name}`}
        >
          <div className="min-w-0 flex-1">
            <p>
              {file.signin ? (
                <Trans>
                  <span className="font-medium">{file.name}</span> is not read: a sign-in is no longer kept as a
                  Credential. Rewrite removes the file; a sign-in the project asked for itself moves to its flow.json.
                </Trans>
              ) : (
                <Trans>
                  <span className="font-medium">{file.name}</span> is not read: its file lists its sign-in the older
                  way. Rewrite updates the file; its variables and values stay.
                </Trans>
              )}
            </p>
            <p className="truncate text-xs text-muted-foreground" title={file.path}>
              {failed[file.path] ?? file.path}
            </p>
          </div>
          <Button size="sm" variant="outline" disabled={busy === file.path} onClick={() => void rewrite(file)}>
            <Trans>Rewrite</Trans>
          </Button>
        </li>
      ))}
    </ul>
  );
};

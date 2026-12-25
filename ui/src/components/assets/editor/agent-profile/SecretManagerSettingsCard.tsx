/**
 * The project's secret-manager vaults as the deploy dialog shows them: the same row as everywhere else, one per
 * vault. "Add vault" adds one in place, with the same picker the footer's secret-manager chip opens.
 */
import { useState } from 'react';
import { Trans } from '@lingui/react/macro';
import type { ActiveVault } from '@sdk';

import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import { VaultRow } from '@src/components/credentials/VaultRow';
import { Button } from '@src/components/ui/button';

export function SecretManagerSettingsCard({
  projectId,
  vaults,
  onAdded,
  onDone,
}: {
  projectId: string;
  vaults: ActiveVault[];
  onAdded: () => void;
  onDone: () => void;
}) {
  const [adding, setAdding] = useState(false);
  if (adding)
    return (
      <SecretVaultPicker
        projectId={projectId}
        onCancel={() => setAdding(false)}
        onDone={() => {
          setAdding(false);
          onAdded();
        }}
      />
    );
  return (
    <div className="flex flex-col gap-3" data-testid="secret-manager-settings">
      <span className="text-sm font-medium">
        <Trans>Secret manager settings</Trans>
      </span>
      {vaults.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          <Trans>This project has no vault yet.</Trans>
        </p>
      ) : (
        <div className="divide-y rounded-md border">
          {vaults.map((v) => (
            <VaultRow
              key={`${v.scope}-${v.name}`}
              projectId={projectId}
              vault={v}
              siblings={vaults.length}
              testId={`secret-manager-vault-${v.name}`}
            />
          ))}
        </div>
      )}
      <div className="flex justify-between">
        <Button size="sm" variant="ghost" onClick={() => setAdding(true)} data-testid="secret-manager-settings-add">
          <Trans>+ Add vault</Trans>
        </Button>
        <Button size="sm" variant="outline" onClick={onDone} data-testid="secret-manager-settings-done">
          <Trans>Done</Trans>
        </Button>
      </div>
    </div>
  );
}

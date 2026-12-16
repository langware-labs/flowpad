/**
 * The project's secret-manager vaults as the deploy dialog shows them: which manager holds each, and its own
 * configuration. "Add vault" adds one in place, with the same picker the footer's secret-manager chip opens.
 */
import { useState } from 'react';
import { Trans } from '@lingui/react/macro';
import type { ActiveVault } from '@sdk';

import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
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
        <ul className="flex flex-col gap-2 text-xs">
          {vaults.map((v) => (
            <li
              key={`${v.scope}-${v.name}`}
              className="rounded-md border p-2"
              data-testid={`secret-manager-vault-${v.name}`}
            >
              <div className="flex items-center justify-between">
                <span className="font-medium">
                  {v.name} · {v.manager_title}
                </span>
                {v.is_default && (
                  <span className="text-muted-foreground">
                    <Trans>default</Trans>
                  </span>
                )}
              </div>
              <dl className="mt-1 grid grid-cols-[6rem_1fr] gap-x-2 text-muted-foreground">
                {Object.entries(v.vault.config).map(([k, val]) => (
                  <div key={k} className="contents">
                    <dt>{k}</dt>
                    <dd className="font-mono text-foreground">{String(val)}</dd>
                  </div>
                ))}
              </dl>
              {!v.usable && v.missing_tool && (
                <p className="mt-1 text-amber-600">
                  <Trans>Not installed on this computer: {v.missing_tool}</Trans>
                </p>
              )}
            </li>
          ))}
        </ul>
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

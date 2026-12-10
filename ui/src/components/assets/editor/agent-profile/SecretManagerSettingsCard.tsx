/**
 * The project's secret-manager vaults as the deploy dialog shows them: which manager holds each, and its own
 * configuration. Read-only here — adding or changing a vault is `flow secrets vault add` or the project's Credentials
 * settings; this card says where, so the person is not sent hunting.
 */
import { Trans } from '@lingui/react/macro';
import type { ActiveVault } from '@sdk';

import { Button } from '@src/components/ui/button';

export function SecretManagerSettingsCard({
  vaults,
  onDone,
}: {
  projectId: string;
  vaults: ActiveVault[];
  onDone: () => void;
}) {
  return (
    <div className="flex flex-col gap-3" data-testid="secret-manager-settings">
      <span className="text-sm font-medium">
        <Trans>Secret manager settings</Trans>
      </span>
      {vaults.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          <Trans>This project has no vault yet. Add one with `flow secrets vault add`.</Trans>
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
      <div className="flex justify-end">
        <Button size="sm" variant="outline" onClick={onDone} data-testid="secret-manager-settings-done">
          <Trans>Done</Trans>
        </Button>
      </div>
    </div>
  );
}

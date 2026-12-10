/**
 * "Set value" for one row of the Environment table: the value is typed here (Direct — it travels with the Launch), or
 * named as a key in a secret manager's vault (the value stays there until Launch). Test only checks that the vault
 * holds the key; Save is never gated on it.
 */
import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { credentialsService, SecretScope, type ActiveVault, type VaultKeyCheck } from '@sdk';

import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { errorMessage } from '@src/lib/error-message';

import type { EnvRef, EnvRow } from './DeploymentEnvironmentTable';
import { SecretManagerSettingsCard } from './SecretManagerSettingsCard';

type Mode = 'manager' | 'direct';

export type SavedValue = { mode: 'direct'; value: string } | { mode: 'manager'; ref: EnvRef };

/** The way a deployed agent reads the value from its machine: the SDK's own call, shown so nobody has to guess. */
const sdkSnippet = (variable: string) =>
  `from flow_sdk.secrets.active import read_from_vault\n\nvalue = (await read_from_vault(["${variable}"]))["${variable}"].get_secret_value()`;

export function SetValuePanel({
  row,
  projectId,
  typed,
  ref_,
  onCancel,
  onSave,
}: {
  row: EnvRow;
  projectId: string;
  typed: string;
  ref_: EnvRef | null;
  onCancel: () => void;
  onSave: (value: SavedValue) => void;
}) {
  const { t } = useLingui();
  const [mode, setMode] = useState<Mode>(typed ? 'direct' : 'manager');
  const [value, setValue] = useState(typed);
  const [vaults, setVaults] = useState<ActiveVault[] | null>(null);
  const [vault, setVault] = useState(ref_?.vault ?? '');
  const [key, setKey] = useState(ref_?.key ?? row.variable);
  const [checking, setChecking] = useState(false);
  const [answer, setAnswer] = useState<VaultKeyCheck | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    credentialsService
      .vaultList(projectId)
      .then((list) => {
        if (!alive) return;
        setVaults(list.rows);
        setVault((current) => current || list.rows.find((v) => v.is_default)?.name || list.rows[0]?.name || '');
      })
      .catch((e) => alive && setProblem(errorMessage(e, t`Could not read this project's vaults.`)));
    return () => {
      alive = false;
    };
  }, [projectId, t]);

  const test = async () => {
    setChecking(true);
    setProblem(null);
    try {
      setAnswer(await credentialsService.vaultHas(projectId, vault, key.trim()));
    } catch (e) {
      setProblem(errorMessage(e, t`Could not check the vault.`));
    } finally {
      setChecking(false);
    }
  };

  const chosen = vaults?.find((v) => v.name === vault) ?? null;
  const canSave = mode === 'direct' ? value.length > 0 : vault !== '' && key.trim() !== '';

  if (settingsOpen)
    return (
      <SecretManagerSettingsCard projectId={projectId} vaults={vaults ?? []} onDone={() => setSettingsOpen(false)} />
    );

  return (
    <div className="flex flex-col gap-3" data-testid="set-value-panel">
      <div className="flex items-center justify-between">
        <span className="font-mono text-sm">{row.variable}</span>
        <SegmentedControl<Mode>
          options={[
            ['manager', t`Secret manager`],
            ['direct', t`Direct`],
          ]}
          value={mode}
          onChange={(next) => {
            setMode(next);
            setAnswer(null);
          }}
          testId="set-value-mode"
          ariaLabel={t`Where the value comes from`}
        />
      </div>
      {mode === 'direct' ? (
        <>
          <Input
            type="password"
            autoComplete="off"
            className="h-8 font-mono text-xs"
            placeholder={row.variable}
            aria-label={row.variable}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            data-testid="set-value-direct"
          />
          <p className="text-xs text-muted-foreground">
            <Trans>
              Travels with the Launch and is placed on the machine. Not recommended — prefer a secret manager.
            </Trans>
          </p>
          {row.hubMade && (
            <p className="text-xs text-muted-foreground" data-testid="set-value-own-key-help">
              <Trans>
                Your own key: in your cloud project create a service account, give it read-only (viewer) roles only,
                create a JSON key for it and paste that key here. Flowpad makes and renews keys only inside its own
                organization.
              </Trans>
            </p>
          )}
        </>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <select
              className="h-8 rounded-md border border-input bg-background px-2 text-xs"
              value={vault}
              onChange={(e) => {
                setVault(e.target.value);
                setAnswer(null);
              }}
              aria-label={t`Vault`}
              data-testid="set-value-vault"
            >
              {vaults === null && <option value="">…</option>}
              {vaults?.length === 0 && <option value="">{t`No vault yet`}</option>}
              {vaults?.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.name} · {v.manager_title}
                </option>
              ))}
            </select>
            <Input
              className="h-8 flex-1 font-mono text-xs"
              value={key}
              aria-label={t`Key in the vault`}
              onChange={(e) => {
                setKey(e.target.value);
                setAnswer(null);
              }}
              data-testid="set-value-key"
            />
            <Button
              size="sm"
              variant="outline"
              className="h-8"
              disabled={!canSave || checking}
              onClick={() => void test()}
              data-testid="set-value-test"
            >
              {checking && <Loader2 className="me-1 h-3 w-3 animate-spin" />}
              <Trans>Test</Trans>
            </Button>
          </div>
          {answer && (
            <p
              className={answer.found ? 'text-xs text-emerald-600' : 'text-xs text-amber-600'}
              data-testid="set-value-answer"
            >
              {answer.found ? (
                <Trans>Found in {vault}.</Trans>
              ) : answer.reason === 'not_signed_in' ? (
                <Trans>
                  {chosen?.manager_title ?? vault} is not signed in on this machine.{' '}
                  <button
                    type="button"
                    className="underline"
                    onClick={() =>
                      void credentialsService
                        .vaultAccess(projectId, { name: vault, scope: chosen?.scope ?? SecretScope.PROJECT }, 'open')
                        .then(test)
                    }
                  >
                    Open it
                  </button>
                </Trans>
              ) : (
                <Trans>Not found in {vault}.</Trans>
              )}
            </p>
          )}
          {problem && <p className="text-xs text-destructive">{problem}</p>}
          <pre className="overflow-x-auto rounded-md bg-muted p-2 text-[11px]" data-testid="set-value-snippet">
            {sdkSnippet(row.variable)}
          </pre>
          <button
            type="button"
            className="self-start text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            onClick={() => setSettingsOpen(true)}
            data-testid="set-value-manager-settings"
          >
            <Trans>Secret manager settings</Trans>
          </button>
        </>
      )}
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel}>
          <Trans>Cancel</Trans>
        </Button>
        <Button
          size="sm"
          disabled={!canSave}
          onClick={() =>
            onSave(mode === 'direct' ? { mode: 'direct', value } : { mode: 'manager', ref: { vault, key: key.trim() } })
          }
          data-testid="set-value-save"
        >
          <Trans>Save value</Trans>
        </Button>
      </div>
    </div>
  );
}

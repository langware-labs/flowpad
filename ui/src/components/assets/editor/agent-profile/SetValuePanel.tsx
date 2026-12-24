/**
 * "Set value" for one row of the Environment table: the value is typed here (Direct — it travels with the Launch), or
 * named as a key in a secret manager's vault (the value stays there until Launch). Test only checks that the vault
 * holds the key; Save is never gated on it.
 */
import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { credentialsService, SecretScope, VaultKeyAnswer, type ActiveVault, type VaultKeyCheck } from '@sdk';

import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { errorMessage } from '@src/lib/error-message';

import type { EnvRef, EnvRow } from './DeploymentEnvironmentTable';
import { SecretManagerSettingsCard } from './SecretManagerSettingsCard';

/** Where a row's value comes from: a key in a secret manager's vault, or typed here. */
export enum ValueSource {
  Manager = 'manager',
  Direct = 'direct',
}

export type SavedValue = { mode: ValueSource.Direct; value: string } | { mode: ValueSource.Manager; ref: EnvRef };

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
  const [mode, setMode] = useState<ValueSource>(typed ? ValueSource.Direct : ValueSource.Manager);
  const [value, setValue] = useState(typed);
  const [vaults, setVaults] = useState<ActiveVault[] | null>(null);
  const [vault, setVault] = useState(ref_?.vault ?? '');
  const [key, setKey] = useState(ref_?.key ?? row.variable);
  const [checking, setChecking] = useState(false);
  const [answer, setAnswer] = useState<VaultKeyCheck | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [vaultsLoad, setVaultsLoad] = useState(0);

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
  }, [projectId, t, vaultsLoad]);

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
  const canSave = mode === ValueSource.Direct ? value.length > 0 : vault !== '' && key.trim() !== '';

  if (settingsOpen)
    return (
      <SecretManagerSettingsCard
        projectId={projectId}
        vaults={vaults ?? []}
        onAdded={() => setVaultsLoad((n) => n + 1)}
        onDone={() => setSettingsOpen(false)}
      />
    );

  return (
    <div className="flex flex-col gap-3" data-testid="set-value-panel">
      <div className="flex items-center justify-between">
        <span className="font-mono text-sm">{row.variable}</span>
        <SegmentedControl<ValueSource>
          options={[
            [ValueSource.Manager, t`Secret manager`],
            [ValueSource.Direct, t`Direct`],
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
      {mode === ValueSource.Direct ? (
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
          {row.hubMade && (
            <label className="w-fit cursor-pointer text-xs text-muted-foreground underline">
              <Trans>Upload the JSON key file</Trans>
              <input
                type="file"
                accept=".json,application/json"
                className="hidden"
                data-testid="set-value-upload"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (!file) return;
                  const reader = new FileReader();
                  reader.onload = () => {
                    const text = typeof reader.result === 'string' ? reader.result : '';
                    try {
                      JSON.parse(text);
                      setProblem(null);
                      setValue(text.trim());
                    } catch {
                      setProblem(t`That file is not a JSON key.`);
                    }
                  };
                  reader.readAsText(file);
                }}
              />
            </label>
          )}
          <p className="text-xs text-muted-foreground">
            {row.hubMade ? (
              <Trans>Paste a JSON key of a read-only service account from your own cloud project.</Trans>
            ) : (
              <Trans>Sent when you publish. A secret manager is safer.</Trans>
            )}
          </p>
          {problem && <p className="text-xs text-destructive">{problem}</p>}
        </>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <select
              className="h-8 w-0 min-w-0 flex-1 truncate rounded-md border border-input bg-background px-2 text-xs"
              title={chosen ? `${chosen.name} · ${chosen.manager_title}` : undefined}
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
              className="h-8 w-0 min-w-0 flex-1 font-mono text-xs"
              title={key}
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
              ) : answer.reason === VaultKeyAnswer.NOT_SIGNED_IN ? (
                <Trans>
                  {chosen?.manager_title ?? vault} is not signed in on this machine.{' '}
                  <button
                    type="button"
                    className="underline"
                    onClick={() =>
                      void credentialsService
                        .vaultAccess(projectId, { name: vault, scope: chosen?.scope ?? SecretScope.PROJECT }, 'open')
                        .then(test)
                        .catch((e) => setProblem(errorMessage(e, t`Could not open the vault.`)))
                    }
                  >
                    Open it
                  </button>
                </Trans>
              ) : answer.reason === VaultKeyAnswer.UNKNOWN_VAULT ? (
                <Trans>This project has no vault named {vault}.</Trans>
              ) : answer.reason === VaultKeyAnswer.NO_KEY ? (
                <Trans>Enter the key to look up in {vault}.</Trans>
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
            onSave(
              mode === ValueSource.Direct
                ? { mode: ValueSource.Direct, value }
                : { mode: ValueSource.Manager, ref: { vault, key: key.trim() } },
            )
          }
          data-testid="set-value-save"
        >
          <Trans>Save value</Trans>
        </Button>
      </div>
    </div>
  );
}

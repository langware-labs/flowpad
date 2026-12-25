import { useState } from 'react';
import { plural } from '@lingui/core/macro';
import { Trans, useLingui } from '@lingui/react/macro';
import { AlertTriangle, KeyRound } from 'lucide-react';
import { credentialsService, type ActiveVault } from '@sdk';
import { AccessState, saidByTheRow } from '@src/components/credentials/access-look';
import { AccessRow, type AccessButton } from '@src/components/credentials/AccessRow';
import { useSecretManager } from '@src/components/credentials/use-secret-manager';
import { VaultRow } from '@src/components/credentials/VaultRow';
import { AskForHelpDialog } from '@src/components/help/AskForHelpDialog';
import { Button } from '@src/components/ui/button';
import { describeApiError } from '@src/lib/error-message';

/** One stored variable, the vault its value is shared through (`secret_ref`; null: none yet), and whether this
 *  computer has it. */
export interface VarVaultRef {
  env_var: string;
  vault: string | null;
  present: boolean;
}

/**
 * A credential's values travel between people ONLY through the project's vaults (`secret_vaults` in
 * project_manifest.json, docs/secret_share.md). This is the credential's side of that: the vault it reads from as
 * the same row as everywhere else, whose button is what this page came for.
 *
 * - a value missing here → "Unlock and fetch", or Fetch when the vault is open;
 * - every value here → Publish (into the credential's vault, else the project's first);
 * - no vault on the project and a value missing → receiving needs one: Report, through ask-for-help.
 */
export function SecretVaultPanel({
  credentialId,
  name,
  title,
  projectId,
  projectName,
  refs,
  onChanged,
}: {
  credentialId: string;
  name: string;
  title: string;
  projectId: string | null;
  projectName: string;
  refs: VarVaultRef[];
  onChanged: () => Promise<void> | void;
}) {
  const { t } = useLingui();
  const { data, isSuccess } = useSecretManager(projectId);
  const [reporting, setReporting] = useState(false);
  if (!projectId || !isSuccess) return null;
  const { rows } = data;
  const missing = refs.some((r) => !r.present);

  if (!rows.length) {
    if (!missing) return null;
    return (
      <section className="rounded-md border border-destructive/40 px-3 py-3" data-testid="credential-vault-none">
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div className="min-w-0 flex-1 text-sm">
            <p className="font-medium">
              <Trans>Receiving secrets requires a secret manager vault on the project.</Trans>
            </p>
            <p className="mt-1 text-muted-foreground">
              <Trans>{projectName} has none, so its values have nowhere to come from.</Trans>
            </p>
          </div>
          <Button size="sm" onClick={() => setReporting(true)} data-testid="credential-vault-report">
            <Trans>Report</Trans>
          </Button>
        </div>
        {reporting && (
          <AskForHelpDialog
            open
            onOpenChange={setReporting}
            projectId={projectId}
            origin="credential"
            initialTitle={t`${projectName} has no secret manager`}
            initialNotes={t`I received the ${title} credential, but ${projectName} has no secret manager vault to fetch its values from. Please set one up on the project.`}
            onAsked={() => setReporting(false)}
          />
        )}
      </section>
    );
  }

  const named = [...new Set(refs.map((r) => r.vault).filter((v): v is string => !!v))];
  const used = named.length ? named : [rows[0].name];
  return (
    <section aria-labelledby="credential-vault" data-testid="credential-vault">
      <h2 id="credential-vault" className="mb-2 text-[13px] font-semibold">
        <Trans>Vault</Trans>
      </h2>
      <div className="divide-y rounded-md border">
        {used.map((vaultName) => {
          const vault = rows.find((r) => r.name === vaultName);
          const waiting = refs.filter((r) => !r.present && (r.vault ?? rows[0].name) === vaultName).length;
          return vault ? (
            <CredentialVault
              key={vaultName}
              projectId={projectId}
              vault={vault}
              siblings={rows.length}
              credential={{ id: credentialId, title }}
              name={name}
              waiting={waiting}
              onChanged={onChanged}
            />
          ) : (
            <AccessRow
              key={vaultName}
              testId="credential-vault-unknown"
              icon={<KeyRound className="h-4 w-4 shrink-0 grayscale" />}
              name={vaultName}
              look={{
                state: AccessState.FAILED,
                tone: 'bad',
                word: t`Not in this project`,
                why: t`A variable points at a vault the project does not declare.`,
                asks: false,
              }}
              lg
            />
          );
        })}
      </div>
    </section>
  );
}

/** One vault a credential's values are in, with fetch and publish on its row; what went wrong is said there too. */
function CredentialVault({
  projectId,
  vault,
  siblings,
  credential,
  name,
  waiting,
  onChanged,
}: {
  projectId: string;
  vault: ActiveVault;
  siblings: number;
  credential: { id: string; title: string };
  name: string;
  /** How many of its values this computer lacks. */
  waiting: number;
  onChanged: () => Promise<void> | void;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const run = async (work: () => Promise<string>, failed: string) => {
    setBusy(true);
    setNote('');
    try {
      setNote(await work());
      await onChanged();
    } catch (error) {
      const { code, message } = describeApiError(error, failed);
      if (!saidByTheRow(code)) setNote(message);
    } finally {
      setBusy(false);
    }
  };
  const fetch = () =>
    void run(async () => {
      const res = await credentialsService.fetch(name, projectId);
      return res.missing.length && !res.denied.length
        ? t`The vault holds no value for it yet. Ask its owner to publish it.`
        : '';
    }, t`Could not fetch the values.`);
  const publish = () =>
    void run(async () => {
      await credentialsService.publish(name, projectId, vault.name);
      return '';
    }, t`It was not written.`);
  const whenOpen: AccessButton = waiting
    ? { label: t`Fetch`, main: true, run: fetch, disabled: busy, testId: 'credential-vault-fetch' }
    : { label: t`Publish`, main: false, run: publish, disabled: busy, testId: 'credential-vault-publish' };
  return (
    <VaultRow
      projectId={projectId}
      vault={vault}
      siblings={siblings}
      need={
        waiting
          ? { word: plural(waiting, { one: '# value waits', other: '# values wait' }), label: t`Unlock and fetch` }
          : undefined
      }
      whenOpen={whenOpen}
      onOpened={waiting ? fetch : undefined}
      credential={credential}
      note={note}
      lg
      testId="credential-vault-row"
    />
  );
}

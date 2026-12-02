import { useCallback, useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { AlertTriangle, Check, Circle, KeyRound, Loader2 } from 'lucide-react';
import {
  credentialsService,
  type DiscoveryCheck,
  type ManagerDiscovery,
  type SecretManagerInfo,
  type SecretVault,
} from '@sdk';
import { flowIconComponent } from '@sdk/react/FlowIcon';
import { DesktopTile, TILE_TIP_DELAY, TileSection } from '@src/components/quick-create/QuickCreatePanel';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { StepCrumbs } from '@src/components/ui/stepped-dialog';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { describeApiError } from '@src/lib/error-message';

/** The manager's own mark (`icon` in its secret_manager.json), a key when it names none. */
function managerIcon(m: SecretManagerInfo) {
  return m.icon ? flowIconComponent(m.icon) : KeyRound;
}

export function managerLabel(m: SecretManagerInfo) {
  return m.title || m.name;
}

/** The chosen manager's opening card: its mark, its name, what it is. */
function ManagerIntro({ manager }: { manager: SecretManagerInfo }) {
  const Icon = managerIcon(manager);
  return (
    <div className="flex items-start gap-3 rounded-md border bg-muted/30 p-3" data-testid="secret-manager-intro">
      <Icon className="h-10 w-10 shrink-0" />
      <div className="min-w-0">
        <div className="font-medium">{managerLabel(manager)}</div>
        {manager.description && <p className="text-xs text-muted-foreground">{manager.description}</p>}
      </div>
    </div>
  );
}

function Field({
  label,
  optional,
  value,
  onChange,
  autoFocus,
  testId,
}: {
  label: string;
  optional?: boolean;
  value: string;
  onChange: (value: string) => void;
  autoFocus?: boolean;
  testId: string;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs font-medium">
      <span>
        {label}
        {optional && (
          <span className="ms-1 font-normal text-muted-foreground">
            <Trans>(optional)</Trans>
          </span>
        )}
      </span>
      <Input value={value} onChange={(e) => onChange(e.target.value)} autoFocus={autoFocus} data-testid={testId} />
    </label>
  );
}

/** A check the setup stops at: it gets the one button. */
const isStop = (c: DiscoveryCheck) => c.state === 'missing' || c.state === 'signed_out' || c.state === 'failed';

/** One check row: ✓ done, ! the stop (with its one button), a dim circle for what comes after it. */
function CheckRow({ check, busy, action }: { check: DiscoveryCheck; busy?: boolean; action?: React.ReactNode }) {
  const pending = check.state === 'pending';
  const stop = isStop(check);
  return (
    <div
      className={`flex min-h-7 items-center gap-2 text-sm ${pending ? 'opacity-40' : ''}`}
      data-testid={`secret-discovery-check-${check.id}`}
      data-state={busy ? 'busy' : check.state}
    >
      {busy ? (
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
      ) : stop ? (
        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-500" />
      ) : pending ? (
        <Circle className="h-3.5 w-3.5 shrink-0" />
      ) : (
        <Check className="h-3.5 w-3.5 shrink-0 text-green-500" />
      )}
      <span>{check.label}</span>
      {check.detail && <span className="truncate text-muted-foreground">· {check.detail}</span>}
      {action && <span className="ms-auto">{action}</span>}
    </div>
  );
}

/**
 * The manager sets itself up: what it checked on this computer, one button at a stop (install, sign in), a
 * list when it must ask (`pick`). Ready → `onReady` saves it at once — nothing is typed.
 */
/** Run a discovery stop's button (install, sign in): busy while it runs, its failure shown, never thrown. The
 *  caller looks again afterwards. */
export async function runDiscoveryStep(
  work: () => Promise<{ ok: boolean; detail: string }>,
  ui: { setBusy: (busy: boolean) => void; setError: (error: string | null) => void; failed: string },
) {
  ui.setBusy(true);
  ui.setError(null);
  try {
    const res = await work();
    if (!res.ok) ui.setError(res.detail || null);
  } catch (err) {
    ui.setError(describeApiError(err, ui.failed).message);
  } finally {
    ui.setBusy(false);
  }
}

export function ManagerDiscoveryView({
  manager,
  found,
  saving,
  onAgain,
  picked,
  setPicked,
}: {
  manager: SecretManagerInfo;
  found: ManagerDiscovery;
  saving: boolean;
  onAgain: (work: () => Promise<{ ok: boolean; detail: string }>) => void;
  picked: string;
  setPicked: (value: string) => void;
}) {
  const stopAt = found.checks.findIndex(isStop);
  const small = 'h-7 px-3';
  const action = (index: number) => {
    if (index !== stopAt) return undefined;
    if (found.needs === 'install')
      return (
        <Button
          size="sm"
          className={small}
          onClick={() => onAgain(() => credentialsService.installManager(manager.name))}
          data-testid="secret-discovery-install"
        >
          <Trans>Install</Trans>
        </Button>
      );
    if (found.needs === 'sign_in')
      return (
        <Button
          size="sm"
          className={small}
          title={found.detail || undefined}
          onClick={() => onAgain(() => credentialsService.signInManager(manager.name))}
          data-testid="secret-discovery-sign-in"
        >
          {manager.sign_in_label || <Trans>Sign in</Trans>}
        </Button>
      );
    return undefined;
  };
  const last = found.checks.length - 1;
  return (
    <div className="flex flex-col gap-1" data-testid="secret-discovery" data-needs={found.needs}>
      {found.checks.map((c, i) => (
        <CheckRow key={c.id} check={c} busy={saving && i === last} action={action(i)} />
      ))}
      {found.needs === 'pick' && found.pick_label && (
        <div className="mt-1.5 text-xs font-medium">{found.pick_label}</div>
      )}
      {found.needs === 'pick' && (
        <div
          className="mt-1.5 flex max-h-64 flex-col gap-1 overflow-y-auto"
          role="radiogroup"
          data-testid="secret-discovery-choices"
        >
          {found.choices.map((c) => (
            <button
              key={c.value}
              type="button"
              role="radio"
              aria-checked={picked === c.value}
              onClick={() => setPicked(c.value)}
              className={`flex h-[34px] shrink-0 items-center whitespace-nowrap gap-2 rounded-md border px-3 text-start text-sm ${picked === c.value ? 'border-primary' : 'border-input'}`}
              data-testid={`secret-discovery-choice-${c.value}`}
            >
              <span className="w-3.5">{picked === c.value ? '●' : '○'}</span>
              <span className="shrink-0">{c.label}</span>
              {c.detail && <span className="truncate text-muted-foreground">· {c.detail}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * Add a vault to the project — a named group of secrets in one secret manager
 * (`secret_vaults` in project_manifest.json, docs/secret_share.md) — then publish this computer's
 * values of `credential` into it. Two steps in place, like adding a connection: a tile per installed
 * manager, then that manager's own screen (its mark, what it is, vault name and its config fields) →
 * `credentialsService.addVault` → publish. Only a place is saved, never a value.
 */
export function SecretVaultPicker({
  projectId,
  credential,
  onSave,
  onDone,
  onCancel,
}: {
  projectId: string;
  /** Saves the vault somewhere else than the project (the instance's global vault): no name is asked. */
  onSave?: (vault: SecretVault) => Promise<void>;
  /** The credential being shared: its local values are published into the new vault. */
  credential?: string;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useLingui();
  const [managers, setManagers] = useState<SecretManagerInfo[] | null>(null);
  const [manager, setManager] = useState<string>('');
  const [vault, setVault] = useState('');
  const [config, setConfig] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** What the chosen manager found: undefined while it looks, null when it cannot (its form is shown). */
  const [found, setFound] = useState<ManagerDiscovery | null | undefined>(undefined);
  const [picked, setPicked] = useState('');

  useEffect(() => {
    let live = true;
    credentialsService
      .listManagers()
      .then((list) => live && setManagers(list))
      .catch((err) => live && (setManagers([]), setError(describeApiError(err, t`Could not list the secret managers.`).message)));
    return () => {
      live = false;
    };
  }, [t]);

  const chosen = managers?.find((m) => m.name === manager);
  const fields = chosen?.config_fields ?? [];
  const ready = (!!onSave || !!vault.trim()) && fields.every((f) => !f.required || (config[f.name] ?? '').trim());

  /** Save `name` → `{manager, config}` here (or where `onSave` keeps it), publish the credential, close. */
  const saveVault = useCallback(
    async (m: SecretManagerInfo, name: string, values: Record<string, string>) => {
      if (onSave) {
        await onSave({ manager: m.name, config: values });
      } else {
        await credentialsService.addVault(projectId, name, { manager: m.name, config: values });
        if (credential) await credentialsService.publish(credential, projectId, name);
      }
      onDone();
    },
    [credential, onDone, onSave, projectId],
  );

  const failed = useCallback(
    (err: unknown, m: SecretManagerInfo) => {
      const { code, message } = describeApiError(err, t`Could not save the vault.`);
      setError(code === 'needs_connection' ? t`Sign in to ${managerLabel(m)} first, then save again.` : message);
    },
    [t],
  );

  /** Ask the manager what it finds; ready → saved and closed with no question. */
  const discover = useCallback(
    async (m: SecretManagerInfo) => {
      setFound(undefined);
      try {
        const res = await credentialsService.discoverManager(m.name, onSave ? null : projectId);
        setFound(res);
        setPicked(res?.choices[0]?.value ?? '');
        if (res && !res.needs) {
          setBusy(true);
          try {
            await saveVault(m, res.name, res.config);
          } catch (err) {
            failed(err, m);
          } finally {
            setBusy(false);
          }
        }
      } catch (err) {
        setFound(null);
        setError(describeApiError(err, t`Could not check ${managerLabel(m)}.`).message);
      }
    },
    [failed, onSave, projectId, saveVault, t],
  );

  /** The stop's one button (install, sign in), then look again. */
  const again = (work: () => Promise<{ ok: boolean; detail: string }>) => {
    if (!chosen) return;
    void runDiscoveryStep(work, { setBusy, setError, failed: t`It did not work.` }).then(() => discover(chosen));
  };

  /** A pick: link the project to that cloud project and look again, or save the vault on that place. */
  const usePicked = async () => {
    if (!chosen || !found || !picked) return;
    setBusy(true);
    setError(null);
    try {
      if (found.links_cloud && !onSave) {
        await credentialsService.setCloudLink(projectId, { provider: found.links_cloud, project_id: picked });
        await discover(chosen);
      } else {
        const field = chosen.choice_field || fields.find((f) => f.required)?.name || 'vault';
        await saveVault(chosen, picked, { ...found.config, [field]: picked });
      }
    } catch (err) {
      failed(err, chosen);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const values = Object.fromEntries(
        Object.entries(config)
          .map(([k, v]) => [k, v.trim()] as const)
          .filter(([, v]) => v),
      );
      await saveVault(chosen, vault.trim(), values);
    } catch (err) {
      failed(err, chosen);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 text-sm" data-testid="secret-vault-picker">
      <div className="flex flex-col gap-1.5">
        <h2>
          <StepCrumbs
            crumbs={
              chosen
                ? [{ label: t`Secret manager`, onClick: busy ? undefined : () => (setManager(''), setFound(undefined)) }, { label: managerLabel(chosen) }]
                : [{ label: t`Secret manager` }]
            }
          />
        </h2>
        {!chosen && (
          <p className="text-muted-foreground">
            <Trans>A vault where this project's shared values live. Teammates fetch from it; values never go into Git or a message.</Trans>
          </p>
        )}
      </div>
      {managers === null ? (
        <Loader2 className="h-4 w-4 animate-spin" />
      ) : !chosen ? (
        <TileSection title={<Trans>Keep the values in</Trans>}>
          {managers.map((m) => (
            <Tooltip key={m.name} delayDuration={TILE_TIP_DELAY}>
              <TooltipTrigger asChild>
                <DesktopTile
                  Icon={managerIcon(m)}
                  label={managerLabel(m)}
                  data-testid={`secret-manager-option-${m.name}`}
                  onClick={() => {
                    setManager(m.name);
                    setConfig({});
                    setError(null);
                    void discover(m);
                  }}
                />
              </TooltipTrigger>
              {/* The tile clips a long name; the tip carries it whole, with what the manager is. */}
              <TooltipContent side="bottom" className="max-w-xs">
                <div className="font-medium">{managerLabel(m)}</div>
                {m.description && <div>{m.description}</div>}
              </TooltipContent>
            </Tooltip>
          ))}
        </TileSection>
      ) : (
        <>
          <ManagerIntro manager={chosen} />
          {found === undefined ? (
            <div
              className="flex items-center gap-2 text-sm text-muted-foreground"
              data-testid="secret-discovery-checking"
            >
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <Trans>Checking {managerLabel(chosen)}…</Trans>
            </div>
          ) : found ? (
            <ManagerDiscoveryView
              manager={chosen}
              found={found}
              saving={busy}
              onAgain={again}
              picked={picked}
              setPicked={setPicked}
            />
          ) : (
            <div className="flex flex-col gap-3">
              {!onSave && (
                <Field label={t`Vault name`} value={vault} onChange={setVault} autoFocus testId="secret-vault-name" />
              )}
              {fields.map((f) => (
                <Field
                  key={f.name}
                  label={f.label}
                  optional={!f.required}
                  value={config[f.name] ?? ''}
                  onChange={(v) => setConfig((c) => ({ ...c, [f.name]: v }))}
                  testId={`secret-vault-field-${f.name}`}
                />
              ))}
            </div>
          )}
        </>
      )}
      {credential && (
        <p className="text-xs text-muted-foreground">
          <Trans>Your local value of {credential} is copied into the vault, and the credential records where it is.</Trans>
        </p>
      )}
      {error && (
        <p className="text-xs text-destructive" data-testid="secret-vault-error">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onCancel} disabled={busy}>
          <Trans>Cancel</Trans>
        </Button>
        {chosen && found === null && (
          <Button onClick={() => void save()} disabled={busy || !ready} data-testid="secret-vault-save">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trans>Save</Trans>}
          </Button>
        )}
        {chosen && found?.needs === 'pick' && picked && (
          <Button onClick={() => void usePicked()} disabled={busy} data-testid="secret-discovery-use">
            {found.links_cloud && !onSave ? <Trans>Link {picked}</Trans> : <Trans>Use {picked}</Trans>}
          </Button>
        )}
      </div>
    </div>
  );
}

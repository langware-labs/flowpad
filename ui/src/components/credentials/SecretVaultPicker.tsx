import { useCallback, useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { KeyRound, Loader2 } from 'lucide-react';
import {
  credentialsService,
  type ActiveVault,
  type DiscoveryCheck,
  type ManagerDiscovery,
  type SecretManagerInfo,
} from '@sdk';
import { flowIconComponent } from '@sdk/react/FlowIcon';
import { DesktopTile, TILE_TIP_DELAY, TileSection } from '@src/components/quick-create/QuickCreateTiles';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { ScopeBar } from '@src/components/ui/scope-bar';
import { StepCrumbs } from '@src/components/ui/stepped-dialog';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { describeApiError } from '@src/lib/error-message';
import { useCheckLook } from './access-look';
import { AccessAction, AccessWord, type AccessButton } from './AccessRow';
import { useLinkCloud, vaultPlace } from './use-secret-manager';

/** The manager's own mark (`icon` in its secret_manager.json), a key when it names none. */
function managerIcon(m: SecretManagerInfo) {
  return m.icon ? flowIconComponent(m.icon) : KeyRound;
}

function managerLabel(m: SecretManagerInfo) {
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

/** One thing checked on this computer: what it is, how it stands, and its one button where the setup stops. */
function CheckRow({
  check,
  manager,
  asking,
  button,
}: {
  check: DiscoveryCheck;
  manager: SecretManagerInfo;
  /** The person is being asked for it now. */
  asking?: string;
  button?: AccessButton;
}) {
  const look = useCheckLook()(check, { vendor: manager.vendor || managerLabel(manager), signsIn: !!manager.cloud_provider });
  return (
    <div
      className="flex min-h-8 items-center gap-2 px-3 text-sm"
      data-testid={`secret-discovery-check-${check.id}`}
      data-state={asking ? 'busy' : check.state}
    >
      <span className="shrink-0">{look.name}</span>
      {check.detail && (
        <span className="min-w-0 truncate text-muted-foreground" title={check.detail}>
          · {check.detail}
        </span>
      )}
      <span className="ms-auto" />
      <AccessWord tone={asking ? 'busy' : look.tone} word={asking || look.word} />
      {button && !asking && <AccessAction button={button} lg />}
    </div>
  );
}

/**
 * The manager sets itself up: what it checked on this computer, one button at a stop (install, sign in), a
 * list when it must ask (`pick`). Ready → it is saved at once: nothing is typed.
 */
function ManagerDiscoveryView({
  manager,
  found,
  busy,
  onAgain,
  picked,
  setPicked,
}: {
  manager: SecretManagerInfo;
  found: ManagerDiscovery;
  busy: boolean;
  onAgain: (work: () => Promise<{ ok: boolean; detail: string }>) => void;
  picked: string;
  setPicked: (value: string) => void;
}) {
  const { t } = useLingui();
  const title = managerLabel(manager);
  const stopAt = found.checks.findIndex(isStop);
  const saving = stopAt < 0 && found.needs !== 'pick' ? found.checks.length - 1 : -1;
  const stop: Partial<Record<ManagerDiscovery['needs'], { button: AccessButton; asking: string }>> = {
    install: {
      button: {
        label: t`Install`,
        main: true,
        run: () => onAgain(() => credentialsService.installManager(manager.name)),
        testId: 'secret-discovery-install',
      },
      asking: t`Installing…`,
    },
    sign_in: {
      button: {
        label: manager.cloud_provider ? t`Sign in` : t`Unlock`,
        main: true,
        run: () => onAgain(() => credentialsService.signInManager(manager.name)),
        testId: 'secret-discovery-sign-in',
      },
      asking: manager.cloud_provider ? t`Finish in your browser` : t`Approve in ${title}`,
    },
  };
  return (
    <div className="flex flex-col gap-2" data-testid="secret-discovery" data-needs={found.needs}>
      <div className="divide-y rounded-md border">
        {found.checks.map((c, i) => (
          <CheckRow
            key={c.id}
            check={c}
            manager={manager}
            button={i === stopAt ? stop[found.needs]?.button : undefined}
            asking={!busy ? undefined : i === stopAt ? stop[found.needs]?.asking : i === saving ? t`Saving…` : undefined}
          />
        ))}
      </div>
      {found.needs === 'pick' && found.pick_label && <div className="text-xs font-medium">{found.pick_label}</div>}
      {found.needs === 'pick' && (
        <div
          className="flex max-h-64 flex-col gap-1 overflow-y-auto"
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
 * `credentialsService.addVault` → publish. With `own` it can be the person's own vault instead, kept on this
 * computer. Only a place is saved, never a value.
 */
export function SecretVaultPicker({
  projectId,
  credential,
  own,
  onDone,
  onCancel,
}: {
  projectId: string;
  /** The person may save it for themselves instead: their vault now, which the new one replaces. */
  own?: { current: ActiveVault | null };
  /** The credential being shared: its local values are published into the new vault. */
  credential?: string;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useLingui();
  const [managers, setManagers] = useState<SecretManagerInfo[] | null>(null);
  const [savedFor, setSavedFor] = useState<'me' | 'project'>('project');
  const mine = !!own && savedFor === 'me';
  const linkCloud = useLinkCloud(projectId);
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
  const currentOwn = own?.current
    ? [own.current.manager_title, vaultPlace(own.current, managers?.find((m) => m.name === own.current?.vault.manager))]
        .filter(Boolean)
        .join(' · ')
    : '';
  const fields = chosen?.config_fields ?? [];
  const ready = (mine || !!vault.trim()) && fields.every((f) => !f.required || (config[f.name] ?? '').trim());

  /** Save `name` → `{manager, config}` for the project (or as the person's own), publish the credential, close. */
  const saveVault = useCallback(
    async (m: SecretManagerInfo, name: string, values: Record<string, string>) => {
      if (mine) {
        await credentialsService.setGlobalVault({ manager: m.name, config: values });
      } else {
        await credentialsService.addVault(projectId, name, { manager: m.name, config: values });
        if (credential) await credentialsService.publish(credential, projectId, name);
      }
      onDone();
    },
    [credential, mine, onDone, projectId],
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
        const res = await credentialsService.discoverManager(m.name, mine ? null : projectId);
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
    [failed, mine, projectId, saveVault, t],
  );

  /** The stop's one button (install, sign in): its failure is shown, then the manager looks again. */
  const again = async (work: () => Promise<{ ok: boolean; detail: string }>) => {
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      const res = await work();
      if (!res.ok) setError(res.detail || null);
    } catch (err) {
      setError(describeApiError(err, t`It did not work.`).message);
    } finally {
      setBusy(false);
    }
    await discover(chosen);
  };

  /** A pick: link the project to that cloud project and look again, or save the vault on that place. */
  const savePicked = async () => {
    if (!chosen || !found || !picked) return;
    setBusy(true);
    setError(null);
    try {
      if (found.links_cloud && !mine) {
        await linkCloud({ provider: found.links_cloud, project_id: picked }, false);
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
                ? [{ label: t`Add vault`, onClick: busy ? undefined : () => (setManager(''), setFound(undefined)) }, { label: managerLabel(chosen) }]
                : [{ label: t`Add vault` }]
            }
          />
        </h2>
        {!chosen &&
          (own ? (
            <div className="mt-2 space-y-1" data-testid="secret-vault-saved-for" data-for={savedFor}>
              <div className="text-sm font-medium">
                <Trans>Saved for</Trans>
              </div>
              <ScopeBar
                value={savedFor}
                onChange={setSavedFor}
                options={[
                  { value: 'me', label: t`Me` },
                  { value: 'project', label: t`Project` },
                ]}
              />
              <p className="text-xs text-muted-foreground">
                {!mine
                  ? t`Goes into git with the project. Teammates read from it.`
                  : own.current
                    ? t`Yours alone, on this computer. It replaces ${currentOwn}.`
                    : t`Yours alone, on this computer.`}
              </p>
            </div>
          ) : (
            <p className="text-muted-foreground">
              <Trans>A vault where this project's shared values live. Teammates fetch from it; values never go into Git or a message.</Trans>
            </p>
          ))}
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
              busy={busy}
              onAgain={(work) => void again(work)}
              picked={picked}
              setPicked={setPicked}
            />
          ) : (
            <div className="flex flex-col gap-3">
              {!mine && (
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
        <p
          className="border-s-2 border-red-500 bg-red-500/10 px-3 py-1.5 text-xs"
          data-testid="secret-vault-error"
          role="alert"
        >
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onCancel}>
          <Trans>Cancel</Trans>
        </Button>
        {chosen && found === null && (
          <Button onClick={() => void save()} disabled={busy || !ready} data-testid="secret-vault-save">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trans>Save</Trans>}
          </Button>
        )}
        {chosen && found?.needs === 'pick' && picked && (
          <Button onClick={() => void savePicked()} disabled={busy} data-testid="secret-discovery-use">
            <Trans>Add vault</Trans>
          </Button>
        )}
      </div>
    </div>
  );
}

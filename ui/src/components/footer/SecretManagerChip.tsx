import { Trans, useLingui } from '@lingui/react/macro';
import {
  CloudDriver,
  credentialsService,
  QueryRequest,
  SecretScope,
  VaultAccess,
  type ActiveVault,
  type CloudLink,
  type DiscoveryChoice,
  type SecretManagerInfo,
} from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { managerLabel, SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import { useCloudAccess, useRefreshSecretManager, useSecretManager, useVaultAccess } from '@src/components/credentials/use-secret-manager';
import { Row, smallBtn } from '@src/components/footer/BrowserChip';
import { Dialog, DialogContent, DialogTitle } from '@src/components/ui/dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useProjectLocation } from '@src/hooks/use-project-location';
import { describeApiError } from '@src/lib/error-message';
import { openExternal } from '@src/lib/open-external';
import { cn } from '@src/lib/utils';
import { CloudProjectPopover, cloudLinkLabel, useCloudLink } from '@src/components/project-home/ProjectCloudProjectCard';
import { Cloud, KeyRound, Loader2 } from 'lucide-react';
import { useEffect, useState } from 'react';

/** Change which place a vault points at (another 1Password vault): the manager's own choices, the current one
 *  marked. Shown for a manager that declares a `choice_field`. */
function ChangeVault({
  projectId,
  row,
  manager,
  onChanged,
}: {
  projectId: string;
  row: ActiveVault;
  manager: SecretManagerInfo;
  onChanged: () => Promise<void>;
}) {
  const { t } = useLingui();
  const field = manager.choice_field ?? '';
  const current = String(row.vault.config?.[field] ?? '');
  const [choices, setChoices] = useState<DiscoveryChoice[] | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const load = async () => {
    setChoices(null);
    setError('');
    try {
      const found = await credentialsService.discoverManager(manager.name, projectId);
      setChoices(found?.choices ?? []);
      if (found?.needs) setError(found.detail || t`${managerLabel(manager)} is not ready on this computer.`);
    } catch (err) {
      setError(describeApiError(err, t`Could not list the vaults.`).message);
      setChoices([]);
    }
  };
  const pick = async (value: string) => {
    if (value === current) return setOpen(false);
    try {
      await credentialsService.addVault(projectId, row.name, {
        manager: manager.name,
        config: { ...row.vault.config, [field]: value },
      });
      setOpen(false);
      await onChanged();
    } catch (err) {
      setError(describeApiError(err, t`Could not change the vault.`).message);
    }
  };
  return (
    <Popover open={open} onOpenChange={(o) => (setOpen(o), o && void load())}>
      <PopoverTrigger asChild>
        <button type="button" className={smallBtn} data-testid={`secret-manager-change-${row.name}`}>
          <Trans>Change</Trans>
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" align="end" className="w-80 p-2" data-testid="secret-manager-change-list">
        <div className="px-2 pb-1 text-xs font-semibold">
          <Trans>{managerLabel(manager)} vault</Trans>
        </div>
        {choices === null ? (
          <Loader2 className="m-2 h-3.5 w-3.5 animate-spin" />
        ) : (
          <div role="radiogroup">
            {choices.map((c) => (
              <button
                key={c.value}
                type="button"
                role="radio"
                aria-checked={c.value === current}
                onClick={() => void pick(c.value)}
                className={cn(
                  'flex h-7 w-full items-center gap-2 rounded-md px-2 text-start text-xs hover:bg-accent',
                  c.value === current && 'bg-accent',
                )}
                data-testid={`secret-manager-change-choice-${c.value}`}
              >
                <span className="w-3">{c.value === current ? '●' : '○'}</span>
                <span>{c.label}</span>
                {c.detail && <span className="text-muted-foreground">· {c.detail}</span>}
              </button>
            ))}
          </div>
        )}
        {error && <div className="px-2 pt-1 text-[11px] text-muted-foreground">{error}</div>}
      </PopoverContent>
    </Popover>
  );
}

const cloudDriversQuery = new QueryRequest({ type: CloudDriver.type, scope: [], name: 'footer:cloud-drivers', query: null });

/** The project's cloud project, with Change: the same picker as the project's Customize card. */
function CloudLinkButton({ projectId, link, onLinked }: { projectId: string; link: CloudLink | null | undefined; onLinked: (link: CloudLink | null) => void }) {
  return (
    <CloudProjectPopover
      projectId={projectId}
      link={link}
      onLinked={onLinked}
      side="top"
      trigger={
        <button type="button" className={smallBtn} data-testid="secret-manager-cloud-change">
          {link ? <Trans>Change</Trans> : <Trans>Link</Trans>}
        </button>
      }
    />
  );
}

/** One cloud's command line on this computer: signed in or not, as whom, and Login or Logout. `linkAction`
 *  is on the row that also carries the project's cloud project. */
function CloudDriverRow({ driver, linked, linkAction }: { driver: CloudDriver; linked?: React.ReactNode; linkAction?: React.ReactNode }) {
  const { t } = useLingui();
  const { access, loading, change, linkBrowser } = useCloudAccess(driver);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');
  const title = driver.title || driver.name || '';
  const state = access?.state;
  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setSaid('');
    try {
      await work();
    } catch (err) {
      setSaid(describeApiError(err, t`Could not reach ${title}.`).message);
    } finally {
      setBusy(false);
    }
  };
  const testId = `cloud-driver-row-${driver.name}`;
  const reason = said || access?.detail || '';
  const to = access?.can_logout ? 'logout' : access?.can_login ? 'login' : null;
  const browsers = access?.browsers ?? [];
  // Where its login opens the provider's page: a linked browser of this computer, else the default one.
  const opensIn = browsers.length > 0 && (
    <label className="inline-flex items-center gap-1">
      <Trans>opens in</Trans>
      <select
        className="max-w-[9rem] truncate rounded border bg-background px-1 text-[11px]"
        value={access?.browser ?? ''}
        disabled={busy}
        onChange={(e) => void act(() => linkBrowser(e.target.value))}
        data-testid={`${testId}-browser`}
      >
        <option value="">{t`Default browser`}</option>
        {browsers.map((one) => (
          <option key={one.id} value={one.id}>
            {one.name || one.id}
          </option>
        ))}
      </select>
    </label>
  );
  const below = [access?.account, linked, opensIn].filter(Boolean);
  return (
    <>
      <Row
        testId={testId}
        data={{ 'data-state': state ?? 'loading' }}
        icon={<FlowIcon icon={driver.icon ?? ''} className={cn('h-3.5 w-3.5 shrink-0', state !== 'signed_in' && 'grayscale')} />}
        name={title}
        note={
          state === 'signed_in' ? (
            <Trans>signed in</Trans>
          ) : state === 'signed_out' ? (
            <Trans>signed out</Trans>
          ) : state === 'not_installed' ? (
            <Trans>not installed here</Trans>
          ) : undefined
        }
        tone={state === 'signed_in' ? 'ok' : state ? 'warn' : 'muted'}
        below={
          below.length > 0 ? (
            <span className="inline-flex flex-wrap items-center gap-x-1">
              {below.map((part, i) => (
                <span key={i} className="inline-flex items-center gap-x-1">
                  {i > 0 && '·'}
                  {part}
                </span>
              ))}
            </span>
          ) : undefined
        }
        action={
          <>
            {busy || (loading && !access) ? (
              <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
            ) : to ? (
              <button
                type="button"
                className={smallBtn}
                title={to === 'logout' ? t`Sign ${title} out on this computer, in every terminal` : undefined}
                onClick={() => void act(() => change(to))}
                data-testid={`${testId}-${to}`}
              >
                {to === 'logout' ? <Trans>Logout</Trans> : <Trans>Login</Trans>}
              </button>
            ) : null}
            {linkAction}
          </>
        }
      />
      {reason && <div className="px-3 pb-1.5 text-[11px] text-muted-foreground">{reason}</div>}
    </>
  );
}

/** The cloud command lines on this computer, one row each; the project's cloud project is on the row of its
 *  provider (the first row while none is linked). With no cloud driver here, the link alone. */
export function CloudRows({ projectId }: { projectId: string }) {
  const [link, setLink] = useCloudLink(projectId);
  const { data: drivers = [] } = useEntitiesQuery<CloudDriver>(cloudDriversQuery);
  const linkAction = <CloudLinkButton projectId={projectId} link={link} onLinked={setLink} />;
  const linked = link ? cloudLinkLabel(link) : link === null ? <Trans>no project linked</Trans> : '';
  if (!drivers.length)
    return (
      <Row
        testId="secret-manager-row-cloud"
        icon={<Cloud className="h-3.5 w-3.5 shrink-0" />}
        name={<Trans>Cloud provider</Trans>}
        note={link ? cloudLinkLabel(link) : link === null ? <Trans>not linked</Trans> : ''}
        tone="muted"
        action={linkAction}
      />
    );
  const holder = drivers.find((d) => d.name === link?.provider) ?? drivers[0];
  return (
    <>
      {drivers.map((driver) => (
        <CloudDriverRow
          key={String(driver.id)}
          driver={driver}
          linked={driver === holder ? linked : undefined}
          linkAction={driver === holder ? linkAction : undefined}
        />
      ))}
    </>
  );
}

/** A vault's manager as its own mark: in its colours while this computer can read the vault, grey while it
 *  cannot (sealed, signed out, not installed, not known yet). A key when there is no vault, or no mark. */
function SecretManagerIcon({ vault, className }: { vault: ActiveVault | null; className: string }) {
  const ready = vault?.access?.state === VaultAccess.OPEN;
  const look = cn(className, 'shrink-0', !ready && 'grayscale');
  return vault?.icon ? <FlowIcon icon={vault.icon} className={look} /> : <KeyRound className={look} />;
}

/** A vault's access in a word; "" while nobody asked. */
function useAccessWord() {
  const { t } = useLingui();
  return (vault: ActiveVault): string => {
    switch (vault.access?.state) {
      case VaultAccess.OPEN:
        return t`open`;
      case VaultAccess.SEALED:
        return t`sealed`;
      case VaultAccess.NOT_INSTALLED:
        return t`not installed here`;
      default:
        return '';
    }
  };
}

/** One vault: its access on this computer (open / sealed), Open or Close, and a click on its name opens
 *  it in the manager's own screen. */
function VaultRow({ projectId, row, selected, children }: { projectId: string; row: ActiveVault; selected: boolean; children?: React.ReactNode }) {
  const { t } = useLingui();
  const accessWord = useAccessWord();
  const { asking, change } = useVaultAccess(projectId, row, true);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');
  const { access } = row;
  const state = access?.state;
  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setSaid('');
    try {
      await work();
    } catch (err) {
      setSaid(describeApiError(err, t`Could not reach the vault.`).message);
    } finally {
      setBusy(false);
    }
  };
  const link = () =>
    act(async () => {
      const url = await credentialsService.vaultLink(projectId, row);
      if (url) openExternal(url);
      else setSaid(t`${row.manager_title} has no link to a vault — open it in the app.`);
    });
  const testId = row.scope === SecretScope.GLOBAL ? 'secret-manager-row-global' : `secret-manager-row-${row.name}`;
  const reason = said || access?.detail || (state === VaultAccess.NOT_INSTALLED ? t`${row.missing_tool || row.manager_title} is not installed on this computer.` : '');
  return (
    <div data-state={state ?? 'loading'} data-testid={`${testId}-state`}>
      <Row
        testId={testId}
        icon={<SecretManagerIcon vault={row} className="h-3.5 w-3.5" />}
        name={row.scope === SecretScope.GLOBAL ? <Trans>Global</Trans> : row.name}
        note={[accessWord(row), row.manager_title].filter(Boolean).join(' · ')}
        tone={state === VaultAccess.OPEN ? 'ok' : state === VaultAccess.SEALED || state === VaultAccess.NOT_INSTALLED ? 'warn' : 'muted'}
        selected={selected}
        onSelect={() => void link()}
        action={
          <>
            {children}
            {busy || (asking && !access) ? (
              <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
            ) : access?.can_close ? (
              <button type="button" className={smallBtn} onClick={() => void act(() => change('close'))} data-testid={`${testId}-close`}>
                <Trans>Close</Trans>
              </button>
            ) : access?.can_open ? (
              <button type="button" className={smallBtn} onClick={() => void act(() => change('open'))} data-testid={`${testId}-open`}>
                <Trans>Open</Trans>
              </button>
            ) : state === VaultAccess.NOT_INSTALLED && row.scope === SecretScope.PROJECT ? (
              <button
                type="button"
                className={smallBtn}
                onClick={() => void act(async () => void (await credentialsService.vaultSetup(projectId, row.name)))}
                data-testid={`${testId}-setup`}
              >
                <Trans>Set up</Trans>
              </button>
            ) : null}
          </>
        }
      />
      {reason && <div className="px-3 pb-1.5 text-[11px] text-muted-foreground">{reason}</div>}
    </div>
  );
}

/** Footer chip: the secret manager in use here — the person's pick, else the project's default vault, else
 *  this instance's — as its own mark, coloured while it can be read ({@link SecretManagerIcon}). It opens the
 *  project's vaults and the global one: the check mark is the one in use; "Use here" picks another for this
 *  computer only. It renders `useSecretManager` and calls actions. */
export function SecretManagerChip() {
  const { t } = useLingui();
  const started = useAfterPrimaryContent();
  const { project } = useProjectLocation();
  const projectId = project?.id ? String(project.id) : null;
  const { data, isSuccess } = useSecretManager(projectId, { enabled: started });
  const refresh = useRefreshSecretManager();
  const accessWord = useAccessWord();
  useVaultAccess(projectId, data.active, started && !data.active?.access);
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState<'project' | 'global' | null>(null);
  const [managers, setManagers] = useState<SecretManagerInfo[]>([]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    credentialsService
      .listManagers()
      .then((list) => live && setManagers(list))
      .catch(() => live && setManagers([]));
    return () => {
      live = false;
    };
  }, [open]);
  /** Managers whose vault can be re-pointed (a `choice_field`): they get Change. */
  const choosable = new Map(managers.filter((m) => m.choice_field).map((m) => [m.name, m]));

  if (!projectId || !isSuccess) return null;

  const { rows, active } = data;
  const label = active
    ? [active.manager_title, active.scope === SecretScope.GLOBAL ? t`global` : active.name, accessWord(active)].filter(Boolean).join(' · ')
    : t`No secret manager`;
  const change = async (write: Promise<unknown>) => {
    await write;
    await refresh();
  };
  const globalActive = active?.scope === SecretScope.GLOBAL;
  /** Pick `name` for this computer, or — on the picked row — go back to the project's own choice. */
  const pickButton = (name: string, isActive: boolean) =>
    isActive && !active?.picked ? null : (
      <button
        type="button"
        className={smallBtn}
        onClick={() => void change(credentialsService.setVaultPick(projectId, isActive ? '' : name))}
        title={isActive ? t`Go back to the project's default` : t`Use this vault on this computer`}
        data-testid={isActive ? 'secret-manager-unpick' : `secret-manager-pick-${name}`}
      >
        {isActive ? <Trans>Reset</Trans> : <Trans>Use here</Trans>}
      </button>
    );

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            data-testid="footer-secret-manager-chip"
            data-manager={active?.vault.manager}
            data-access={active ? (active.access?.state ?? VaultAccess.UNKNOWN) : undefined}
            data-scope={active?.scope}
            aria-label={label}
            title={label}
            className={cn(
              'relative flex shrink-0 items-center rounded-sm border border-transparent px-1.5 text-[10px] hover:bg-accent',
              !active && 'text-muted-foreground',
            )}
          >
            <SecretManagerIcon vault={active} className="h-3 w-3" />
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-96 p-0" data-testid="secret-manager-picker">
          <div className="px-3 py-2 text-xs font-semibold">
            <Trans>Secret manager</Trans>
          </div>
          {rows.map((row) => (
            <VaultRow key={row.name} projectId={projectId} row={row} selected={!globalActive && active?.name === row.name}>
              {choosable.get(row.vault.manager) && (
                <ChangeVault projectId={projectId} row={row} manager={choosable.get(row.vault.manager)!} onChanged={refresh} />
              )}
              {pickButton(row.name, !globalActive && active?.name === row.name)}
              {!row.is_default && (
                <button
                  type="button"
                  className={smallBtn}
                  onClick={() => void change(credentialsService.setDefaultVault(projectId, row.name))}
                  data-testid={`secret-manager-make-default-${row.name}`}
                >
                  <Trans>Make default</Trans>
                </button>
              )}
            </VaultRow>
          ))}
          {data.global ? (
            <VaultRow projectId={projectId} row={data.global} selected={globalActive}>
              {pickButton('global', globalActive)}
              <button type="button" className={smallBtn} onClick={() => void change(credentialsService.setGlobalVault(null))}>
                <Trans>Remove</Trans>
              </button>
            </VaultRow>
          ) : (
            <Row
              testId="secret-manager-row-global"
              icon={<KeyRound className="h-3.5 w-3.5 shrink-0" />}
              name={<Trans>Global</Trans>}
              note={<Trans>none</Trans>}
              tone="muted"
              action={
                <button
                  type="button"
                  className={smallBtn}
                  data-testid="secret-manager-global-set"
                  onClick={() => {
                    setOpen(false);
                    setAdding('global');
                  }}
                >
                  <Trans>Set</Trans>
                </button>
              }
            />
          )}
          {projectId && <CloudRows projectId={projectId} />}
          <button
            type="button"
            data-testid="secret-manager-add"
            onClick={() => {
              setOpen(false);
              setAdding('project');
            }}
            className="flex w-full border-t px-3 py-1.5 text-xs text-primary hover:bg-accent"
          >
            <Trans>+ Add vault</Trans>
          </button>
        </PopoverContent>
      </Popover>
      <Dialog open={adding !== null} onOpenChange={(o) => !o && setAdding(null)}>
        <DialogContent className="w-[480px] p-5" data-testid="secret-manager-add-dialog">
          <DialogTitle className="sr-only">
            <Trans>Secret manager</Trans>
          </DialogTitle>
          <SecretVaultPicker
            projectId={projectId}
            onSave={adding === 'global' ? async (vault) => void (await credentialsService.setGlobalVault(vault)) : undefined}
            onCancel={() => setAdding(null)}
            onDone={() => {
              setAdding(null);
              void refresh();
            }}
          />
        </DialogContent>
      </Dialog>
    </>
  );
}

import { useState } from 'react';
import { plural } from '@lingui/core/macro';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  Credential,
  credentialsService,
  SecretScope,
  VaultAccess,
  type ActiveVault,
  type CloudProvider,
} from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { KeyRound } from 'lucide-react';
import { AskForHelpDialog } from '@src/components/help/AskForHelpDialog';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { DropdownMenuItem, DropdownMenuSeparator } from '@src/components/ui/dropdown-menu';
import { useContext } from '@src/hooks/useContext';
import { describeApiError } from '@src/lib/error-message';
import { openExternal } from '@src/lib/open-external';
import { cn } from '@src/lib/utils';
import {
  AccessAct,
  AccessState,
  shownState,
  useAccessLook,
  vaultState,
  type AccessAbout,
  type AccessLook,
} from './access-look';
import { AccessRow, MenuLink, MenuPick, type AccessButton, type MenuChoice } from './AccessRow';
import { useCredentialsStatus } from './use-credentials';
import {
  useActing,
  useCloudDrivers,
  useNeedsVault,
  useRefreshSecretManager,
  useSecretManagers,
  useVaultAccess,
  vaultPlace,
} from './use-secret-manager';

/** A vault's manager as its own mark: in its colours while this computer can read the vault, grey while it cannot.
 *  A key when there is no vault, or no mark. */
export function VaultIcon({ vault, className }: { vault: ActiveVault | null; className: string }) {
  const ready = vault?.access?.state === VaultAccess.OPEN && !vault.access.denied && !vault.access.waiting;
  const look = cn(className, 'shrink-0', !ready && 'grayscale');
  return vault?.icon ? <FlowIcon icon={vault.icon} className={look} /> : <KeyRound className={look} />;
}

/** The project's name, when it is the one on screen. */
function useProjectName(projectId: string): string {
  const { project } = useContext();
  return (String(project?.id ?? '') === projectId && project?.name) || '';
}

/** What `vault`'s manager says of itself, as its row needs it. */
export function useVaultAbout(vault: ActiveVault | null) {
  const manager = useSecretManagers().find((m) => m.name === vault?.vault.manager);
  const place = vault ? vaultPlace(vault, manager) : '';
  const about: AccessAbout = {
    kind: 'vault',
    title: vault?.manager_title ?? '',
    inBrowser: !!manager?.cloud_provider,
    detail: vault?.access?.detail,
    failure: vault?.access?.failure,
    account: vault?.access?.account,
    sessions: vault?.access?.sessions,
    tool: vault?.missing_tool,
    idleMinutes: Math.round((manager?.idle_seconds ?? 0) / 60),
    canOpen: !!vault?.access?.can_open,
  };
  return { manager, place, about };
}

/** `vault` as it is drawn now. */
export function useVaultLook(vault: ActiveVault | null, needed = false): AccessLook {
  const lookOf = useAccessLook();
  const { about } = useVaultAbout(vault);
  return lookOf(vaultState(vault?.access, needed), about);
}

/**
 * One vault, on any screen: where it stands on this computer, the one thing to do about it, and the rest behind ⋯.
 * The state is the backend's; what this window just asked for is shown until the answer comes.
 */
export function VaultRow({
  projectId,
  vault,
  siblings = 1,
  check,
  need,
  whenOpen,
  onOpened,
  credential,
  onRemove,
  note,
  lg,
  testId = `vault-row-${vault.name}`,
}: {
  projectId: string;
  vault: ActiveVault;
  /** How many vaults the project has: with more than one, one of them is its default. */
  siblings?: number;
  check?: { on: boolean; pick?: () => void };
  /** This screen waits for the vault: what waits, and what its button says. */
  need?: AccessAbout['need'];
  /** The row's button once the vault is open. */
  whenOpen?: AccessButton;
  /** It was opened from this row. */
  onOpened?: () => void;
  /** The credential this row is about: access is asked of whoever shared it. */
  credential?: { id: string; title: string };
  /** Ask the person before removing it, somewhere that outlives this row (a menu that closes). */
  onRemove?: () => void;
  /** Said under the row when its state has nothing to say. */
  note?: string;
  lg?: boolean;
  testId?: string;
}) {
  const { t } = useLingui();
  const { manager, place, about } = useVaultAbout(vault);
  const lookOf = useAccessLook();
  const projectName = useProjectName(projectId);
  const change = useVaultAccess(projectId, vault, true);
  const { acting, failed, act } = useActing();
  const [removing, setRemoving] = useState(false);
  const [requested, setRequested] = useState(false);
  const [askingHelp, setAskingHelp] = useState<{ title: string; notes: string } | null>(null);
  const unreachable = t`Could not reach the vault.`;

  const known = vaultState(vault.access, !!need);
  const state = shownState(known, acting, failed?.what ?? null);
  useNeedsVault(vault, !!need && known === AccessState.NEEDED);
  const look = lookOf(state, failed ? { ...about, need, detail: failed.why, failure: undefined } : { ...about, need });
  if (note && !look.why) look.why = note;

  /** Whoever shared the credential is asked in that conversation; with none, through the one ask-for-help path. */
  const request = async () => {
    let why = '';
    try {
      if (credential) {
        await new Credential({ id: credential.id } as never).requestSecretAccess(vault.name);
        return setRequested(true);
      }
    } catch (err) {
      why = describeApiError(err, '').message;
    }
    const project = projectName || t`this project`;
    setAskingHelp({
      title: t`Access to ${project} vault ${vault.name}`,
      notes: [
        credential
          ? t`Please give me read access to vault ${vault.name} of ${project}, so I can fetch ${credential.title}.`
          : t`Please give me read access to vault ${vault.name} of ${project}.`,
        why,
      ]
        .filter(Boolean)
        .join('\n\n'),
    });
  };
  const run: Record<AccessAct, () => void> = {
    [AccessAct.OPEN]: () =>
      void act(
        AccessAct.OPEN,
        async () => {
          if ((await change('open'))?.state === VaultAccess.OPEN) onOpened?.();
        },
        unreachable,
      ),
    [AccessAct.CANCEL]: () => void act(AccessAct.CANCEL, () => change('cancel'), unreachable),
    [AccessAct.INSTALL]: () =>
      void act(
        AccessAct.INSTALL,
        async () => {
          const res = await credentialsService.installManager(vault.vault.manager);
          await change('');
          if (!res.ok) throw new Error(res.detail);
        },
        t`It did not install.`,
      ),
    [AccessAct.REQUEST]: () => void act(AccessAct.REQUEST, request, unreachable),
  };
  const asked = requested && look.button?.act === AccessAct.REQUEST;
  const own: AccessButton | undefined = look.button && {
    label: asked ? t`Requested` : look.button.label,
    main: look.button.main,
    disabled: asked,
    run: run[look.button.act],
    testId: `${testId}-${look.button.act}`,
  };
  // A manager that does not say whether it is open: only a read tells, so what the screen came for is offered.
  const button = state === AccessState.OPEN || (state === AccessState.UNKNOWN && whenOpen) ? whenOpen : own;

  const several = siblings > 1 && vault.scope !== SecretScope.GLOBAL;
  return (
    <>
      <AccessRow
        testId={testId}
        icon={<VaultIcon vault={vault} className={lg ? 'h-4 w-4' : 'h-3.5 w-3.5'} />}
        name={vault.manager_title}
        place={several && vault.is_default ? `${place} · ${t`default`}` : place}
        placeTip={vault.scope !== SecretScope.GLOBAL && place !== vault.name ? `${place} (${vault.name})` : place}
        look={look}
        button={button}
        check={check}
        lg={lg}
        menu={
          <VaultMenu
            projectId={projectId}
            vault={vault}
            place={place}
            cloud={(manager?.cloud_provider as CloudProvider) || ''}
            field={manager?.choice_field ?? ''}
            open={known === AccessState.OPEN}
            canMakeDefault={several && !vault.is_default}
            onLock={vault.access?.can_close ? () => void act('close', () => change('close'), unreachable) : undefined}
            onRemove={() => (onRemove ?? (() => setRemoving(true)))()}
            run={(work, otherwise) => void act('menu', work, otherwise)}
            testId={testId}
          />
        }
      />
      {removing && <RemoveVault projectId={projectId} vault={vault} onClose={() => setRemoving(false)} />}
      {askingHelp && (
        <AskForHelpDialog
          open
          onOpenChange={(open) => !open && setAskingHelp(null)}
          projectId={projectId}
          origin="credential"
          initialTitle={askingHelp.title}
          initialNotes={askingHelp.notes}
          onAsked={() => {
            setAskingHelp(null);
            setRequested(true);
          }}
        />
      )}
    </>
  );
}

/** What else can be done with a vault. A person's own is removed at once; the project's is asked about first. */
function VaultMenu({
  projectId,
  vault,
  place,
  cloud,
  field,
  open,
  canMakeDefault,
  onLock,
  onRemove,
  run,
  testId,
}: {
  projectId: string;
  vault: ActiveVault;
  place: string;
  cloud: CloudProvider | '';
  /** The config field that says where the vault points; '': it cannot be changed. */
  field: string;
  open: boolean;
  canMakeDefault: boolean;
  onLock?: () => void;
  onRemove: () => void;
  /** Do it, and say in the row when it did not work. */
  run: (work: () => Promise<unknown>, otherwise: string) => void;
  testId: string;
}) {
  const { t } = useLingui();
  const refresh = useRefreshSecretManager();
  const opensIn = useCloudDrivers().find((d) => d.name === cloud)?.title || vault.manager_title;
  const [choices, setChoices] = useState<MenuChoice[] | null>(null);
  const [note, setNote] = useState('');
  const own = vault.scope === SecretScope.GLOBAL;

  const goTo = async () => {
    const url = await credentialsService.vaultLink(projectId, vault);
    if (!url) throw new Error(t`${vault.manager_title} has no link to a vault. Open it in the app.`);
    openExternal(url);
  };
  const load = async () => {
    setNote('');
    try {
      const found = cloud
        ? await credentialsService.cloudProjects(cloud)
        : await credentialsService.discoverManager(vault.vault.manager, own ? null : projectId);
      setChoices(found?.choices ?? []);
      if (!found?.choices.length) setNote(found?.detail || t`Nothing to choose from.`);
    } catch (err) {
      setChoices([]);
      setNote(describeApiError(err, t`Could not list them.`).message);
    }
  };
  const point = async (value: string) => {
    const spec = { manager: vault.vault.manager, config: { ...vault.vault.config, [field]: value } };
    if (own) await credentialsService.setGlobalVault(spec);
    else await credentialsService.addVault(projectId, vault.name, spec);
    await refresh();
  };
  const makeDefault = async () => {
    await credentialsService.setDefaultVault(projectId, vault.name);
    await refresh();
  };
  const remove = async () => {
    await credentialsService.setGlobalVault(null);
    await refresh();
  };
  return (
    <>
      <MenuLink onSelect={() => run(goTo, t`Could not open it.`)} testId={`${testId}-open-page`}>
        <Trans>Open in {opensIn}</Trans>
      </MenuLink>
      {field && (
        <MenuPick
          label={cloud ? <Trans>Change project</Trans> : <Trans>Change vault</Trans>}
          current={place}
          choices={choices}
          note={note}
          blocked={open ? undefined : t`Unlock first`}
          onOpen={() => void load()}
          onPick={(value) => run(() => point(value), t`Could not change the vault.`)}
          testId={`${testId}-change`}
        />
      )}
      {canMakeDefault && (
        <DropdownMenuItem onSelect={() => run(makeDefault, t`Could not make it the default.`)} data-testid={`${testId}-make-default`}>
          <Trans>Make project default</Trans>
        </DropdownMenuItem>
      )}
      {onLock && (
        <DropdownMenuItem onSelect={onLock} data-testid={`${testId}-close`}>
          <Trans>Lock now</Trans>
        </DropdownMenuItem>
      )}
      <DropdownMenuSeparator />
      <DropdownMenuItem onSelect={() => (own ? run(remove, t`Could not remove it.`) : onRemove())} data-testid={`${testId}-remove`}>
        <Trans>Remove</Trans>
      </DropdownMenuItem>
    </>
  );
}

/** Removing a vault of the project reaches everyone in it: say what reads from it first. */
export function RemoveVault({
  projectId,
  vault,
  onClose,
}: {
  projectId: string;
  vault: ActiveVault;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const refresh = useRefreshSecretManager();
  const { manager, place: what } = useVaultAbout(vault);
  const projectName = useProjectName(projectId);
  const { data: status } = useCredentialsStatus(projectId);
  const where = manager?.vendor || vault.manager_title;
  const readers = (status?.credentials ?? [])
    .map((c) => ({ title: c.title || c.name, count: c.vars.filter((v) => v.secret_ref?.vault === vault.name).length }))
    .filter((c) => c.count > 0);
  const values = plural(
    readers.reduce((sum, c) => sum + c.count, 0),
    { one: '# value', other: '# values' },
  );
  const first = readers[0]?.title ?? '';
  const description = !readers.length
    ? t`Nothing here reads from it. Its values stay in ${where}.`
    : readers.length === 1
      ? t`${first} reads ${values} from it. They stay in ${where}, but teammates can no longer fetch them.`
      : t`${first} and ${plural(readers.length - 1, { one: '# more credential', other: '# more credentials' })} read ${values} from it. They stay in ${where}, but teammates can no longer fetch them.`;
  const remove = async () => {
    await credentialsService.removeVault(projectId, vault.name);
    await refresh();
  };
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={projectName ? t`Remove ${what} from ${projectName}?` : t`Remove ${what} from this project?`}
      description={description}
      confirmLabel={t`Remove`}
      cancelLabel={t`Cancel`}
      variant="destructive"
      onConfirm={() => void remove()}
      testId="vault-remove"
    />
  );
}

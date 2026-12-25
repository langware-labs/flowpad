import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { credentialsService, type CloudDriver, type CloudLink, type CloudProvider } from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { DropdownMenuCheckboxItem, DropdownMenuItem, DropdownMenuSeparator } from '@src/components/ui/dropdown-menu';
import { describeApiError } from '@src/lib/error-message';
import { openExternal } from '@src/lib/open-external';
import { cn } from '@src/lib/utils';
import { AccessAct, AccessState, accountState, shownState, useAccessLook } from './access-look';
import { AccessRow, MenuLink, MenuPick, type AccessButton, type MenuChoice } from './AccessRow';
import { useActing, useCloudAccess, useCloudLink, useSecretManagers } from './use-secret-manager';

/**
 * One cloud's account on this computer: the same row as a vault's. It says who is signed in, or, with `shows`
 * "project", which cloud project this project uses. The project, the browser it signs in with and Sign out are in ⋯.
 */
export function CloudAccountRow({
  projectId,
  driver,
  shows = 'account',
  slot,
  lg,
}: {
  projectId: string;
  driver: CloudDriver;
  shows?: 'account' | 'project';
  /** Keep room for the check of the rows above it. */
  slot?: boolean;
  lg?: boolean;
}) {
  const { t } = useLingui();
  const { access, askAgain, change, linkBrowser } = useCloudAccess(driver);
  const { acting, failed, act } = useActing();
  const { link, keep } = useCloudLink(projectId);
  const lookOf = useAccessLook();
  const provider = (driver.name ?? '') as CloudProvider;
  const title = driver.title || provider;
  const unreachable = t`Could not reach ${title}.`;
  const known = accountState(access);
  const manager = useSecretManagers({ enabled: known === AccessState.NOT_INSTALLED }).find(
    (m) => m.cloud_provider === provider,
  );
  const project = link?.provider === provider ? link.project_id : '';

  const state = shownState(known, acting, failed?.what ?? null);
  const look = lookOf(state, {
    kind: 'account',
    title,
    inBrowser: true,
    detail: failed?.why || access?.detail,
    canOpen: !!access?.can_login,
  });
  const run: Partial<Record<AccessAct, () => void>> = {
    [AccessAct.OPEN]: () => void act(AccessAct.OPEN, () => change('login'), unreachable),
    [AccessAct.CANCEL]: () => void act(AccessAct.CANCEL, () => change('cancel'), unreachable),
    [AccessAct.INSTALL]:
      manager &&
      (() =>
        void act(
          AccessAct.INSTALL,
          async () => {
            const res = await credentialsService.installManager(manager.name);
            askAgain();
            if (!res.ok) throw new Error(res.detail);
          },
          t`It did not install.`,
        )),
  };
  const testId = `cloud-driver-row-${provider}`;
  const does = look.button && run[look.button.act];
  const button: AccessButton | undefined = look.button &&
    does && { label: look.button.label, main: look.button.main, run: does, testId: `${testId}-${look.button.act}` };
  return (
    <AccessRow
      testId={testId}
      icon={
        <FlowIcon
          icon={driver.icon ?? ''}
          className={cn('shrink-0', lg ? 'h-4 w-4' : 'h-3.5 w-3.5', state !== AccessState.OPEN && 'grayscale')}
        />
      }
      name={title}
      place={shows === 'project' ? project || t`no project` : state === AccessState.OPEN ? access?.account : ''}
      look={look}
      button={button}
      check={slot ? { on: false } : undefined}
      lg={lg}
      menu={
        <>
          {driver.console_url && (
            <MenuLink
              onSelect={() => openExternal(driver.console_url.replace('{project}', encodeURIComponent(project)))}
              testId={`${testId}-open-page`}
            >
              <Trans>Open in {title}</Trans>
            </MenuLink>
          )}
          <CloudProjectPick
            provider={provider}
            project={project}
            signedIn={known === AccessState.OPEN}
            onPick={(link, asDefault) =>
              void act(
                'menu',
                async () => keep(await credentialsService.setCloudLink(projectId, link, asDefault)),
                t`Could not link the project.`,
              )
            }
            testId={`${testId}-project`}
          />
          {!!access?.browsers?.length && (
            <MenuPick
              label={<Trans>Sign in with</Trans>}
              value={
                access.browsers.find((b) => b.id === access.browser)?.name ||
                access.default_browser ||
                t`Default browser`
              }
              current={access.browser ?? ''}
              choices={[
                { value: '', label: access.default_browser || t`Default browser` },
                ...access.browsers.map((b) => ({ value: b.id, label: b.name || b.id })),
              ]}
              onPick={(browser) => void act('menu', () => linkBrowser(browser), unreachable)}
              testId={`${testId}-browser`}
            />
          )}
          {access?.can_logout && (
            <DropdownMenuItem
              onSelect={() => void act('close', () => change('logout'), unreachable)}
              title={t`Sign ${title} out on this computer, in every terminal`}
              data-testid={`${testId}-logout`}
            >
              <Trans>Sign out</Trans>
            </DropdownMenuItem>
          )}
        </>
      }
    />
  );
}

/** The project's cloud project, picked from the account's own; it can also become the one new projects start with. */
function CloudProjectPick({
  provider,
  project,
  signedIn,
  onPick,
  testId,
}: {
  provider: CloudProvider;
  project: string;
  signedIn: boolean;
  onPick: (link: CloudLink, asDefault: boolean) => void;
  testId: string;
}) {
  const { t } = useLingui();
  const [choices, setChoices] = useState<MenuChoice[] | null>(null);
  const [note, setNote] = useState('');
  const [asDefault, setAsDefault] = useState(true);
  const load = async () => {
    setNote('');
    try {
      const found = await credentialsService.cloudProjects(provider);
      setChoices(found?.choices ?? []);
      if (!found?.choices.length) setNote(found?.detail || t`This account has no projects.`);
    } catch (err) {
      setChoices([]);
      setNote(describeApiError(err, t`Could not list the projects.`).message);
    }
  };
  return (
    <MenuPick
      label={<Trans>Cloud project</Trans>}
      value={project || t`none`}
      current={project}
      choices={choices}
      note={note}
      blocked={signedIn ? undefined : t`Sign in first`}
      onOpen={() => void load()}
      onPick={(id) => onPick({ provider, project_id: id }, asDefault)}
      testId={testId}
    >
      {!!choices?.length && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuCheckboxItem
            checked={asDefault}
            onCheckedChange={(on) => setAsDefault(on === true)}
            onSelect={(e) => e.preventDefault()}
            className="text-xs"
            data-testid={`${testId}-as-default`}
          >
            <Trans>Default for new projects on this machine</Trans>
          </DropdownMenuCheckboxItem>
        </>
      )}
    </MenuPick>
  );
}

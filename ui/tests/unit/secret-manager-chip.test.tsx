/** The footer's secret manager: its icon, and the menu of vaults and accounts it opens. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CLOUD_DRIVER_CHANGED_TAG,
  credentialsService,
  OpenFailure,
  SECRETS_CHANGED_TAG,
  SecretScope,
  VaultAccess,
  type ActiveVault,
  type SecretManagerInfo,
  type SecretVaultList,
  type VaultAccessState,
} from '@sdk';
import { EventBus } from '@sdk/tags/EventBus';
import { connectionManager } from '@sdk/websocket';
import { TooltipProvider } from '@src/components/ui/tooltip';

vi.mock('@sdk/react/primary-content', () => ({ useAfterPrimaryContent: () => true }));
vi.mock('@src/hooks/use-project-location', () => ({ useProjectLocation: () => ({ project: { id: 'p-1' } }) }));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'p-1', name: 'storefront' } }) }));
vi.mock('@src/components/help/AskForHelpDialog', () => ({ AskForHelpDialog: () => <div data-testid="ask-for-help" /> }));
const clouds = vi.hoisted(() => ({ data: [] as unknown[] }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => clouds }));
vi.mock('@sdk/react/FlowIcon', () => ({
  FlowIcon: ({ icon, className }: { icon: string; className: string }) => <i data-testid="mark" data-icon={icon} className={className} />,
}));

import { SecretManagerChip } from '@src/components/footer/SecretManagerChip';

const says = (state: VaultAccess, over: Partial<VaultAccessState> = {}): VaultAccessState => ({
  state, can_open: state === VaultAccess.SEALED, can_close: state === VaultAccess.OPEN, detail: '', waiting: false,
  failure: OpenFailure.NONE, denied: false, account: '', sessions: 0, ...over,
});
const own = (access: VaultAccessState | null): ActiveVault => ({
  scope: SecretScope.GLOBAL, name: 'global', vault: { manager: 'onepassword', config: { vault: 'Private' } },
  manager_title: '1Password', icon: 'brands.1password', missing_tool: '', usable: true, access, is_default: false,
});
const team = (name: string, access = says(VaultAccess.OPEN), is_default = true): ActiveVault => ({
  scope: SecretScope.PROJECT, name, vault: { manager: 'gcp', config: { project: name } }, manager_title: 'Google Secret Manager',
  icon: 'brands.google-secret-manager', missing_tool: '', usable: true, access, is_default,
});
const MANAGERS = [
  { name: 'onepassword', title: '1Password', choice_field: 'vault', idle_seconds: 600 },
  { name: 'gcp', title: 'Google Secret Manager', vendor: 'Google', choice_field: 'project', cloud_provider: 'gcp' },
] as SecretManagerInfo[];

/** A backend: what it knows, and what a change of a vault's access makes of it. */
function backend(known: Partial<SecretVaultList>, onChange: (change: string) => void = () => {}) {
  const list = { vaults: {}, rows: [], global: null, active: null, ...known } as SecretVaultList;
  vi.spyOn(credentialsService, 'vaultList').mockImplementation(() => Promise.resolve({ ...list }));
  const access = vi.spyOn(credentialsService, 'vaultAccess').mockImplementation((_p, _v, change) => {
    onChange(change ?? '');
    return Promise.resolve(list.active?.access ?? says(VaultAccess.UNKNOWN));
  });
  const pick = vi.spyOn(credentialsService, 'setVaultPick').mockResolvedValue(list);
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue(MANAGERS);
  vi.spyOn(credentialsService, 'cloudLink').mockResolvedValue({ link: null, default: null, effective: null });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <SecretManagerChip />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return { list, access, pick };
}
const mine = (access: VaultAccessState | null) => ({ global: own(access), active: own(access) });

const chip = () => screen.findByTestId('footer-secret-manager-chip');
const open = async () => fireEvent.click(await chip());
const row = (name: string) => screen.findByTestId(`secret-manager-row-${name}`);
/** A row's ⋯ menu, opened from the keyboard. */
async function more(name: string) {
  fireEvent.keyDown(await screen.findByTestId(`secret-manager-row-${name}-more`), { key: 'Enter' });
  return screen.findByTestId(`secret-manager-row-${name}-menu`);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  clouds.data = [];
});

describe('the icon', () => {
  it('no vault: a key, and no manager is asked', async () => {
    const { access } = backend({});
    expect(await chip()).toHaveAttribute('aria-label', 'No secret manager');
    expect((await chip()).querySelector('.lucide-key-round')).toBeInTheDocument();
    expect(screen.queryByTestId('secret-manager-asks')).toBeNull();
    expect(access).not.toHaveBeenCalled();
  });

  it.each<[string, VaultAccessState, string, { grey: boolean; asks: boolean }]>([
    ['open', says(VaultAccess.OPEN), 'Unlocked', { grey: false, asks: false }],
    ['locked by itself', says(VaultAccess.SEALED), 'Locked', { grey: true, asks: false }],
    ['needed', says(VaultAccess.SEALED, { sessions: 1 }), 'Locked · 1 session waits', { grey: true, asks: true }],
    ['asking the person', says(VaultAccess.SEALED, { waiting: true }), 'Waiting for you', { grey: true, asks: true }],
    ['not unlocked', says(VaultAccess.SEALED, { failure: OpenFailure.DISMISSED }), 'Did not unlock', { grey: true, asks: true }],
    ['refused', says(VaultAccess.OPEN, { denied: true }), 'No access', { grey: true, asks: true }],
    ['not installed', says(VaultAccess.NOT_INSTALLED), 'Not installed', { grey: true, asks: true }],
  ])('%s', async (_what, access, word, { grey, asks }) => {
    const { access: ask } = backend(mine(access));
    await waitFor(async () => expect(await chip()).toHaveAttribute('aria-label', `1Password · Private · ${word}`));
    expect(screen.getByTestId('mark').classList.contains('grayscale')).toBe(grey);
    expect(!!screen.queryByTestId('secret-manager-asks')).toBe(asks);
    expect(ask, 'a known state is not asked for again').not.toHaveBeenCalled();
  });

  it('a state nobody asked for is asked for once, and then shown', async () => {
    const { list, access } = backend(mine(null), () => Object.assign(list, mine(says(VaultAccess.OPEN))));
    await waitFor(async () => expect(await chip()).toHaveAttribute('data-access', 'open'));
    expect(access).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['the backend says so', () => void EventBus.emit(SECRETS_CHANGED_TAG, 'secret_manager:vaults', {})],
    ['the connection came back', () => void connectionManager.emit('on_reconnected')],
  ])('a change made elsewhere shows without a reload: %s', async (_why, happens) => {
    const { list } = backend(mine(says(VaultAccess.OPEN)));
    expect(await screen.findByTestId('mark')).not.toHaveClass('grayscale');
    Object.assign(list, mine(says(VaultAccess.SEALED)));
    act(happens);
    await waitFor(() => expect(screen.getByTestId('mark')).toHaveClass('grayscale'));
  });
});

it('a cloud account that changed while the menu was closed is right when it opens', async () => {
  const asked = vi.fn().mockResolvedValue({ state: 'signed_out', can_login: true });
  clouds.data = [{ id: 'gcp-1', name: 'gcp', title: 'Google Cloud', access: asked }];
  backend(mine(says(VaultAccess.OPEN)));
  await open();
  const account = () => screen.findByTestId('cloud-driver-row-gcp');
  await waitFor(async () => expect(await account()).toHaveAttribute('data-state', 'shut'));
  await open(); // closes it
  asked.mockResolvedValue({ state: 'signed_in', account: 'dana@acme.com', can_logout: true });
  act(() => void EventBus.emit(CLOUD_DRIVER_CHANGED_TAG, 'cloud_driver:gcp', {}));
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(2));
  await open();
  await waitFor(async () => expect(await account()).toHaveTextContent('dana@acme.comSigned in'));
});

describe('a vault row', () => {
  it('Unlock waits for the person, Cancel stops it, and the lock is in ⋯', async () => {
    let answer = () => {};
    const { list, access } = backend(mine(says(VaultAccess.SEALED)), (change) => {
      if (change === 'close') Object.assign(list, mine(says(VaultAccess.SEALED)));
    });
    await open();
    access.mockImplementationOnce(() => new Promise((done) => (answer = () => done(says(VaultAccess.SEALED)))));
    fireEvent.click(await screen.findByTestId('secret-manager-row-global-open'));
    expect(await row('global')).toHaveTextContent('Approve in 1Password');
    // The second click of a double click lands on Cancel, which took the button's place.
    fireEvent.click(screen.getByTestId('secret-manager-row-global-cancel'), { detail: 2 });
    expect(access).not.toHaveBeenLastCalledWith('p-1', { name: 'global', scope: 'global' }, 'cancel');
    fireEvent.click(screen.getByTestId('secret-manager-row-global-cancel'));
    await waitFor(() => expect(access).toHaveBeenLastCalledWith('p-1', { name: 'global', scope: 'global' }, 'cancel'));
    act(answer);
    await waitFor(async () => expect(await row('global')).toHaveAttribute('data-state', 'shut'));

    Object.assign(list, mine(says(VaultAccess.OPEN)));
    fireEvent.click(screen.getByTestId('secret-manager-row-global-open'));
    await waitFor(async () => expect(await row('global')).toHaveTextContent('Unlocked'));
    expect(screen.queryByTestId('secret-manager-row-global-open'), 'a row that is fine has no button').toBeNull();
    fireEvent.click(within(await more('global')).getByText('Lock now'));
    await waitFor(async () => expect(await row('global')).toHaveAttribute('data-state', 'shut'));
  });

  it('an unlock that could not be asked says why, and offers it again', async () => {
    const { access } = backend(mine(says(VaultAccess.SEALED)));
    await open();
    await screen.findByTestId('secret-manager-row-global-open');
    access.mockRejectedValueOnce(new Error('the backend is not running'));
    fireEvent.click(screen.getByTestId('secret-manager-row-global-open'));
    expect(await screen.findByTestId('secret-manager-row-global-why')).toHaveTextContent('the backend is not running');
    expect(screen.getByTestId('secret-manager-row-global-open')).toHaveTextContent('Try again');
  });

  it('Install puts the command line on this computer and asks again', async () => {
    const { list } = backend(mine(says(VaultAccess.NOT_INSTALLED)));
    const install = vi.spyOn(credentialsService, 'installManager').mockImplementation(() => {
      Object.assign(list, mine(says(VaultAccess.SEALED)));
      return Promise.resolve({ ok: true, detail: '' });
    });
    await open();
    fireEvent.click(await screen.findByTestId('secret-manager-row-global-install'));
    await waitFor(async () => expect(await row('global')).toHaveAttribute('data-state', 'shut'));
    expect(install).toHaveBeenCalledWith('onepassword');
  });

  it('Change vault lists the choices, checks the current one, and is off while locked', async () => {
    const { list } = backend(mine(says(VaultAccess.OPEN)));
    vi.spyOn(credentialsService, 'discoverManager').mockResolvedValue({
      choices: ['Private', 'Shared'].map((v) => ({ value: v, label: v, detail: '' })),
    } as never);
    const save = vi.spyOn(credentialsService, 'setGlobalVault').mockResolvedValue(null);
    await open();
    await more('global');
    fireEvent.keyDown(screen.getByTestId('secret-manager-row-global-change'), { key: 'ArrowRight' });
    expect(await screen.findByTestId('secret-manager-row-global-change-Private')).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByTestId('secret-manager-row-global-change-Shared'));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ manager: 'onepassword', config: { vault: 'Shared' } }));

    Object.assign(list, mine(says(VaultAccess.SEALED)));
    act(() => void EventBus.emit(SECRETS_CHANGED_TAG, 'secret_manager:vaults', {}));
    await waitFor(async () => expect(await row('global')).toHaveAttribute('data-state', 'shut'));
    await more('global');
    expect(screen.getByTestId('secret-manager-row-global-change')).toHaveAttribute('title', 'Unlock first');
  });
});

describe('the project’s vaults and your own', () => {
  const both = (picked = false): Partial<SecretVaultList> => {
    const mineToo = own(says(VaultAccess.OPEN));
    return {
      rows: [team('acme-prod')],
      global: mineToo,
      active: picked ? { ...mineToo, picked: true } : team('acme-prod'),
    };
  };

  it('a click on your own uses it here; a click on the project’s goes back to it', async () => {
    const { pick } = backend(both());
    await open();
    expect(await row('acme-prod')).toHaveAttribute('data-in-use');
    expect(screen.getByText('Me')).toBeInTheDocument();
    fireEvent.click(await screen.findByTestId('secret-manager-row-acme-prod-pick'));
    expect(pick, 'it is already in use').not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('secret-manager-row-global-pick'));
    expect(pick).toHaveBeenLastCalledWith('p-1', 'global');

    cleanup();
    const again = backend(both(true));
    await open();
    expect(await screen.findByText('Me · used on this computer')).toBeInTheDocument();
    fireEvent.click(await screen.findByTestId('secret-manager-row-acme-prod-pick'));
    expect(again.pick).toHaveBeenLastCalledWith('p-1', '');
  });

  it('only a project with two vaults has a default to choose', async () => {
    backend(both());
    await open();
    expect(within(await more('acme-prod')).queryByText('Make project default')).toBeNull();

    cleanup();
    backend({ rows: [team('acme-prod'), team('acme-dev', says(VaultAccess.OPEN), false)], active: team('acme-prod') });
    const makeDefault = vi.spyOn(credentialsService, 'setDefaultVault').mockResolvedValue({} as never);
    await open();
    expect(await row('acme-prod')).toHaveTextContent('acme-prod · default');
    fireEvent.click(within(await more('acme-dev')).getByText('Make project default'));
    expect(makeDefault).toHaveBeenCalledWith('p-1', 'acme-dev');
  });

  it('your own is removed at once', async () => {
    backend(both());
    const forget = vi.spyOn(credentialsService, 'setGlobalVault').mockResolvedValue(null);
    await open();
    fireEvent.click(within(await more('global')).getByText('Remove'));
    expect(forget).toHaveBeenCalledWith(null);
    expect(screen.queryByTestId('vault-remove')).toBeNull();
  });

  const reads = (title: string, vault: string, count: number) => ({
    name: title, title, vars: Array.from({ length: count }, (_, i) => ({ env_var: `V${i}`, secret_ref: { vault, key: `V${i}` } })),
  });
  it.each([
    ['nobody', [reads('Stripe', 'other', 2)], 'Nothing here reads from it. Its values stay in Google.'],
    ['one', [reads('Stripe', 'acme-prod', 2)], 'Stripe reads 2 values from it. They stay in Google, but teammates can no longer fetch them.'],
    [
      'several',
      [reads('Stripe', 'acme-prod', 2), reads('Slack', 'acme-prod', 1)],
      'Stripe and 1 more credential read 3 values from it. They stay in Google, but teammates can no longer fetch them.',
    ],
  ])('the project’s is asked about first, saying what reads from it: %s', async (_who, credentials, sentence) => {
    vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials } as never);
    backend(both());
    const remove = vi.spyOn(credentialsService, 'removeVault').mockResolvedValue({});
    await open();
    fireEvent.click(within(await more('acme-prod')).getByText('Remove'));
    const dialog = await screen.findByTestId('vault-remove');
    expect(dialog).toHaveTextContent('Remove acme-prod from storefront?');
    await waitFor(() => expect(dialog).toHaveTextContent(sentence));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('vault-remove-confirm'));
    expect(remove).toHaveBeenCalledWith('p-1', 'acme-prod');
  });
});

/** The footer's secret manager chip: which manager is in use (its mark) and whether it can be read now (its colour). */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CLOUD_DRIVER_CHANGED_TAG, credentialsService, SECRETS_CHANGED_TAG, SecretScope, VaultAccess, type ActiveVault, type VaultAccessState } from '@sdk';
import { EventBus } from '@sdk/tags/EventBus';
import { connectionManager } from '@sdk/websocket';

vi.mock('@sdk/react/primary-content', () => ({ useAfterPrimaryContent: () => true }));
vi.mock('@src/hooks/use-project-location', () => ({ useProjectLocation: () => ({ project: { id: 'p-1' } }) }));
const clouds = vi.hoisted(() => ({ data: [] as unknown[] }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => clouds }));
vi.mock('@sdk/react/FlowIcon', () => ({
  FlowIcon: ({ icon, className }: { icon: string; className: string }) => <i data-testid="mark" data-icon={icon} className={className} />,
}));

import { SecretManagerChip } from '@src/components/footer/SecretManagerChip';

const says = (state: VaultAccess): VaultAccessState => ({
  state, can_open: state === VaultAccess.SEALED, can_close: state === VaultAccess.OPEN, detail: '',
});
const vault = (access: VaultAccessState | null): ActiveVault => ({
  scope: SecretScope.GLOBAL, name: 'global', vault: { manager: 'onepassword', config: { vault: 'Flowpad' } },
  manager_title: '1Password', icon: 'brands.1password', missing_tool: '', usable: true, access, is_default: false,
});

/** A backend: what it knows of the one vault, and what its manager would answer. */
function backend(known: ActiveVault | null, answer: VaultAccess = VaultAccess.SEALED) {
  const state = { known, answer };
  vi.spyOn(credentialsService, 'vaultList').mockImplementation(() => Promise.resolve({ vaults: {}, rows: [], global: state.known, active: state.known }));
  const access = vi.spyOn(credentialsService, 'vaultAccess').mockImplementation((_p, _v, change) => {
    if (change) state.answer = change === 'open' ? VaultAccess.OPEN : VaultAccess.SEALED;
    state.known = vault(says(state.answer));
    return Promise.resolve(says(state.answer));
  });
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([]);
  vi.spyOn(credentialsService, 'cloudLink').mockResolvedValue({ link: null, default: null, effective: null });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SecretManagerChip />
    </QueryClientProvider>,
  );
  return { state, access };
}

const chip = () => screen.findByTestId('footer-secret-manager-chip');
const mark = async () => (await chip()).querySelector('[data-testid="mark"]');

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  clouds.data = [];
});

it('no vault: a key, and no manager is asked', async () => {
  const { access } = backend(null);
  expect(await chip()).toHaveAttribute('title', 'No secret manager');
  expect((await chip()).querySelector('.lucide-key-round')).toBeInTheDocument();
  expect(await mark()).toBeNull();
  expect(access).not.toHaveBeenCalled();
});

it.each([
  [VaultAccess.OPEN, 'open', false],
  [VaultAccess.SEALED, 'sealed', true],
  [VaultAccess.NOT_INSTALLED, 'not installed here', true],
])("the manager's own mark, %s", async (state, word, grey) => {
  const { access } = backend(vault(says(state)));
  expect(await chip()).toHaveAttribute('title', `1Password · global · ${word}`);
  expect(await mark()).toHaveAttribute('data-icon', 'brands.1password');
  expect((await mark())!.classList.contains('grayscale')).toBe(grey);
  expect(access, 'a known state is not asked for again').not.toHaveBeenCalled();
});

it('a state nobody asked for is grey, asked for once, and then shown', async () => {
  const { access } = backend(vault(null), VaultAccess.OPEN);
  await waitFor(async () => expect(await chip()).toHaveAttribute('data-access', 'open'));
  expect(await mark()).not.toHaveClass('grayscale');
  expect(access).toHaveBeenCalledTimes(1);
});

it.each([
  ['the backend says so', () => void EventBus.emit(SECRETS_CHANGED_TAG, 'secret_manager:vaults', {})],
  ['the connection came back', () => void connectionManager.emit('on_reconnected')],
])('a change made elsewhere shows without a reload: %s', async (_why, happens) => {
  const { state } = backend(vault(says(VaultAccess.OPEN)));
  expect(await mark()).not.toHaveClass('grayscale');
  state.known = vault(says(VaultAccess.SEALED));
  act(happens);
  await waitFor(async () => expect(await mark()).toHaveClass('grayscale'));
});

it('Open and Close in the menu colour the chip and the row together', async () => {
  backend(vault(says(VaultAccess.SEALED)));
  fireEvent.click(await chip());
  fireEvent.click(await screen.findByTestId('secret-manager-row-global-open'));
  fireEvent.click(await screen.findByTestId('secret-manager-row-global-close').then((close) => {
    expect(screen.getAllByTestId('mark').map((m) => m.classList.contains('grayscale'))).toEqual([false, false]);
    return close;
  }));
  await screen.findByTestId('secret-manager-row-global-open');
  expect(screen.getAllByTestId('mark').map((m) => m.classList.contains('grayscale'))).toEqual([true, true]);
});

it.each([
  ['signed_in', false],
  ['signed_out', true],
  ['not_installed', true],
])("a cloud command line's mark follows the same rule: %s", async (state, grey) => {
  clouds.data = [{ id: 'c-1', name: 'gcp', title: 'Google Cloud', icon: 'brands.gcp', access: () => Promise.resolve({ state }) }];
  backend(null);
  fireEvent.click(await chip());
  const row = await screen.findByTestId('cloud-driver-row-gcp');
  await waitFor(() => expect(row).toHaveAttribute('data-state', state));
  expect(row.querySelector('[data-testid="mark"]')!.classList.contains('grayscale')).toBe(grey);
});

it.each([
  ['another window signed in', () => void EventBus.emit(CLOUD_DRIVER_CHANGED_TAG, 'cloud_driver:gcp', {})],
  ['back from a sign-in in a terminal', () => void window.dispatchEvent(new Event('focus'))],
])('a cloud sign-in made elsewhere shows in an open menu: %s', async (_why, happens) => {
  let state = 'signed_out';
  clouds.data = [{ id: 'c-1', name: 'gcp', title: 'Google Cloud', icon: 'brands.gcp', access: () => Promise.resolve({ state }) }];
  backend(null);
  fireEvent.click(await chip());
  const row = await screen.findByTestId('cloud-driver-row-gcp');
  await waitFor(() => expect(row).toHaveAttribute('data-state', 'signed_out'));
  state = 'signed_in';
  act(happens);
  await waitFor(() => expect(row).toHaveAttribute('data-state', 'signed_in'));
});

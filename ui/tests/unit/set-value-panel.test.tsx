/** Deploying: a key that could not be looked up in a locked vault answers with the vault's own row. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { credentialsService, OpenFailure, SecretScope, VaultAccess, VaultKeyAnswer, type ActiveVault, type VaultAccessState } from '@sdk';

vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: [] }) }));
vi.mock('@src/components/help/AskForHelpDialog', () => ({ AskForHelpDialog: () => null }));

import { SetValuePanel } from '@src/components/assets/editor/agent-profile/SetValuePanel';

const says = (state: VaultAccess): VaultAccessState => ({
  state, can_open: state === VaultAccess.SEALED, can_close: state === VaultAccess.OPEN, detail: '', waiting: false,
  failure: OpenFailure.NONE, denied: false, account: '', sessions: 0,
});
const team = (state: VaultAccess): ActiveVault => ({
  scope: SecretScope.PROJECT, name: 'acme-prod', vault: { manager: 'gcp', config: {} }, manager_title: 'Google Secret Manager',
  icon: '', missing_tool: '', usable: true, access: says(state), is_default: true,
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('locked: the answer is the vault’s row; unlocking looks the key up again', async () => {
  let state = VaultAccess.SEALED;
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([]);
  vi.spyOn(credentialsService, 'vaultList').mockImplementation(() =>
    Promise.resolve({ vaults: {}, rows: [team(state)], global: null, active: null }),
  );
  vi.spyOn(credentialsService, 'vaultAccess').mockImplementation((_p, _v, change) => {
    if (change === 'open') state = VaultAccess.OPEN;
    return Promise.resolve(says(state));
  });
  const has = vi.spyOn(credentialsService, 'vaultHas').mockImplementation((_p, vault, key) => {
    const found = state === VaultAccess.OPEN;
    return Promise.resolve({ vault, key, found, detail: '', reason: found ? VaultKeyAnswer.HELD : VaultKeyAnswer.NOT_SIGNED_IN });
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetValuePanel
        row={{ variable: 'STRIPE_KEY' } as never}
        projectId="p-1"
        typed=""
        ref_={null}
        onCancel={vi.fn()}
        onSave={vi.fn()}
      />
    </QueryClientProvider>,
  );
  await vi.waitFor(() => expect(screen.getByTestId('set-value-vault')).toHaveValue('acme-prod'));
  fireEvent.click(screen.getByTestId('set-value-test'));
  expect(await screen.findByTestId('vault-row-acme-prod')).toHaveTextContent('Google Secret Manager· acme-prodLockedUnlock');
  fireEvent.click(screen.getByTestId('vault-row-acme-prod-open'));
  expect(await screen.findByText('Found in acme-prod.')).toBeInTheDocument();
  expect(has).toHaveBeenCalledTimes(2);
});

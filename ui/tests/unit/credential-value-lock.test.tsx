import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { credentialsService, dataContext, OpenFailure, SecretScope, TypeId, VaultAccess, type ActiveVault, type VaultAccessState } from '@sdk';
import { CredentialValueLock } from '@src/components/conversation/CredentialValueLock';

let credential: object | null = null;
vi.mock('@sdk/react/hooks', () => ({ useEntity: () => ({ data: credential }), useOnTag: () => {} }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: [] }) }));
vi.mock('@src/components/help/AskForHelpDialog', () => ({ AskForHelpDialog: () => null }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() } }),
}));
vi.mock('@src/components/credentials/use-credentials', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useRefreshCredentials: () => async () => {},
}));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));

const TYPEID = new TypeId('credential', '550ff3e3-69a4-4595-adf0-248b3870795e');
const REF = { secret_ref: { vault: 'team', key: 'BRIGHT_DATA_API' } };

const says = (over: Partial<VaultAccessState> = {}): VaultAccessState => ({
  state: VaultAccess.OPEN, can_open: false, can_close: true, detail: '', waiting: false, failure: OpenFailure.NONE,
  denied: false, account: '', sessions: 0, ...over,
});

function stub({
  sealed = [],
  vars = {},
  present = false,
  access = says(),
}: {
  sealed?: object[];
  vars?: object;
  present?: boolean;
  access?: VaultAccessState;
}) {
  credential = { name: 'bright_data', project_id: 'p-1', vars };
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
  vi.spyOn(credentialsService, 'sealedIncoming').mockResolvedValue(sealed as never);
  const status = vi.spyOn(credentialsService, 'status').mockResolvedValue({
    credentials: [{ name: 'bright_data', vars: [{ env_var: 'BRIGHT_DATA_API', present }] }],
  } as never);
  const team = {
    scope: SecretScope.PROJECT, name: 'team', vault: { manager: 'onepassword', config: { vault: 'GTM Studio' } },
    manager_title: '1Password', icon: '', missing_tool: '', usable: true, access, is_default: true,
  } as ActiveVault;
  vi.spyOn(credentialsService, 'vaultList').mockImplementation(() =>
    Promise.resolve({ vaults: {}, rows: [{ ...team }], global: null, active: null }),
  );
  vi.spyOn(credentialsService, 'vaultAccess').mockImplementation((_p, _v, change) => {
    if (change === 'open') team.access = says();
    return Promise.resolve(team.access ?? says());
  });
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([
    { name: 'onepassword', title: '1Password', choice_field: 'vault' } as never,
  ]);
  return status;
}
const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CredentialValueLock typeId={TYPEID} conversationId="c-1" />
    </QueryClientProvider>,
  );

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('CredentialValueLock — a lock only when the value travelled too', () => {
  it('no sealed card and no vault ref: no lock (definition only)', async () => {
    stub({ vars: { BRIGHT_DATA_API: {} } });
    mount();
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId('credential-lock')).toBeNull();
  });

  it('a vault ref decides the route from the credential row — no project status read until opened', async () => {
    const status = stub({ vars: { BRIGHT_DATA_API: REF } });
    mount();
    expect((await screen.findByTestId('credential-lock')).dataset.route).toBe('vault');
    expect(status).not.toHaveBeenCalled();
  });

  it('secured transfer: short line, Fill in calls the sealed fill, details behind ⓘ', async () => {
    stub({
      sealed: [
        {
          message_id: 'm-1',
          transfer_id: 't-1',
          credential_name: 'bright_data',
          sender_name: 'Eran',
          state: 'pending',
          expires_at: '',
          variables: ['BRIGHT_DATA_API'],
        },
      ],
    });
    const fill = vi
      .spyOn(credentialsService, 'sealedFill')
      .mockResolvedValue({ filled: ['BRIGHT_DATA_API'], credential: 'bright_data' });
    mount();
    const lock = await screen.findByTestId('credential-lock');
    expect(lock.dataset.route).toBe('sealed');
    fireEvent.click(lock);
    expect(await screen.findByText('Eran sent you the key')).toBeTruthy();
    expect(screen.queryByTestId('credential-lock-detail-rows')).toBeNull();
    fireEvent.click(screen.getByTestId('credential-lock-details'));
    expect(screen.getByTestId('credential-lock-detail-rows').textContent).toContain('Names only, never values');
    fireEvent.click(screen.getByTestId('credential-lock-fill'));
    await vi.waitFor(() => expect(fill).toHaveBeenCalledWith('c-1', 'm-1'));
  });

  it('secret manager, locked: the same vault row, and Unlock and fetch does both', async () => {
    stub({ vars: { BRIGHT_DATA_API: REF }, access: says({ state: VaultAccess.SEALED, can_open: true, can_close: false }) });
    const fetch = vi
      .spyOn(credentialsService, 'fetch')
      .mockResolvedValue({ fetched: ['BRIGHT_DATA_API'], missing: [], denied: [], vaults: ['team'] });
    mount();
    fireEvent.click(await screen.findByTestId('credential-lock'));
    expect(await screen.findByText('Key is in 1Password')).toBeTruthy();
    const row = await screen.findByTestId('credential-lock-vault');
    await vi.waitFor(() => expect(row.textContent).toContain('1Password· GTM StudioLocked · 1 value waits'));
    fireEvent.click(screen.getByText('Unlock and fetch'));
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith('bright_data', 'p-1', 'c-1'));
  });

  it('secret manager, no access: Request access on the row', async () => {
    stub({ vars: { BRIGHT_DATA_API: REF }, access: says({ denied: true, account: 'noa@acme.test' }) });
    mount();
    fireEvent.click(await screen.findByTestId('credential-lock'));
    expect((await screen.findByTestId('credential-lock-vault-why')).textContent).toContain('noa@acme.test may not read this vault.');
    expect(screen.getByTestId('credential-lock-vault-request').textContent).toBe('Request access');
  });

  it('secret manager: Fetch reports to the share it came from and shows the test run here', async () => {
    stub({ vars: { BRIGHT_DATA_API: REF } });
    const fetch = vi.spyOn(credentialsService, 'fetch').mockResolvedValue({
      fetched: ['BRIGHT_DATA_API'],
      missing: [],
      denied: [],
      vaults: ['team'],
      test: 'ok',
    });
    mount();
    fireEvent.click(await screen.findByTestId('credential-lock'));
    fireEvent.click(await screen.findByTestId('credential-lock-fetch'));
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith('bright_data', 'p-1', 'c-1'));
    expect(await screen.findByText('Tested here: the provider takes the key.')).toBeTruthy();
  });

  it('secret manager, value already here: Open credential', async () => {
    stub({ vars: { BRIGHT_DATA_API: REF }, present: true });
    mount();
    fireEvent.click(await screen.findByTestId('credential-lock'));
    expect(await screen.findByText('Ready on this machine.')).toBeTruthy();
    expect(screen.getByTestId('credential-lock-open')).toBeTruthy();
  });
});

/** A credential's vault on its own page: the same row as everywhere, whose button is what the page came for. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  Credential,
  credentialsService,
  OpenFailure,
  SecretScope,
  VaultAccess,
  type ActiveVault,
  type VaultAccessState,
} from '@sdk';

// The ask-for-help dialog is its own tested surface; here only that it opens, and with what.
vi.mock('@src/components/help/AskForHelpDialog', () => ({
  AskForHelpDialog: ({ initialTitle, initialNotes }: { initialTitle: string; initialNotes: string }) => (
    <div data-testid="ask-for-help" data-title={initialTitle} data-notes={initialNotes} />
  ),
}));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: [] }) }));

import { SecretVaultPanel } from '@src/components/credentials-view/SecretVaultPanel';
import { useVaultNeeded } from '@src/components/credentials/use-secret-manager';

const says = (state: VaultAccess, over: Partial<VaultAccessState> = {}): VaultAccessState => ({
  state, can_open: state === VaultAccess.SEALED, can_close: state === VaultAccess.OPEN, detail: '', waiting: false,
  failure: OpenFailure.NONE, denied: false, account: '', sessions: 0, ...over,
});
const OPEN = says(VaultAccess.OPEN);
const team = (access: VaultAccessState): ActiveVault => ({
  scope: SecretScope.PROJECT, name: 'team', vault: { manager: 'gcp', config: { project: 'acme-prod' } },
  manager_title: 'Google Secret Manager', icon: '', missing_tool: '', usable: true, access, is_default: true,
});
const ref = (env_var: string, present: boolean, vault: string | null = 'team') => ({ env_var, vault, present });
const onChanged = vi.fn();

/** Whether the footer's icon says somebody waits, as the page sees it. */
const Footer = () => <i data-testid="footer" data-needed={useVaultNeeded({ name: 'team', scope: SecretScope.PROJECT })} />;

function show(refs: ReturnType<typeof ref>[], access: VaultAccessState | null) {
  const list = { vaults: {}, rows: access ? [team(access)] : [], global: null, active: null };
  const read = vi.spyOn(credentialsService, 'vaultList').mockImplementation(() => Promise.resolve({ ...list }));
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([
    { name: 'gcp', choice_field: 'project', cloud_provider: 'gcp' } as never,
  ]);
  const ask = vi.spyOn(credentialsService, 'vaultAccess').mockImplementation((_p, _v, change) => {
    if (change === 'open') list.rows = [team(OPEN)];
    return Promise.resolve(list.rows[0]?.access ?? OPEN);
  });
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SecretVaultPanel
        credentialId="aaaaaaaa-aaaa-4aaa-8aaa-000000000002"
        name="stripe"
        title="Stripe"
        projectId="p-1"
        projectName="storefront"
        refs={refs}
        onChanged={onChanged}
      />
      <Footer />
    </QueryClientProvider>,
  );
  return { ask, read, view };
}
const row = () => screen.findByTestId('credential-vault-row');

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  onChanged.mockReset();
});

describe('SecretVaultPanel — values travel only through the project vaults', () => {
  it('locked with values missing: Unlock and fetch does both, and the footer says it is needed', async () => {
    const fetch = vi.spyOn(credentialsService, 'fetch').mockResolvedValue({ fetched: ['A', 'B'], missing: [], denied: [], vaults: [] });
    show([ref('A', false), ref('B', false)], says(VaultAccess.SEALED));
    await waitFor(async () => expect(await row()).toHaveTextContent('Google Secret Manager· acme-prodLocked · 2 values wait'));
    expect(screen.getByTestId('footer').dataset.needed).toBe('true');
    fireEvent.click(screen.getByText('Unlock and fetch'));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(fetch).toHaveBeenCalledWith('stripe', 'p-1');
    expect(screen.getByTestId('footer').dataset.needed).toBe('false');
  });

  it('open with a value missing: Fetch, and an empty vault is said on the row', async () => {
    vi.spyOn(credentialsService, 'fetch').mockResolvedValue({ fetched: [], missing: ['A'], denied: [], vaults: ['team'] });
    show([ref('A', false)], OPEN);
    fireEvent.click(await screen.findByTestId('credential-vault-fetch'));
    expect(await screen.findByTestId('credential-vault-row-why')).toHaveTextContent('Ask its owner to publish it.');
  });

  it('every value here: Publish into its vault; what went wrong is said on the row', async () => {
    const publish = vi.spyOn(credentialsService, 'publish').mockRejectedValue(new Error('the vault is full'));
    show([ref('A', true)], OPEN);
    fireEvent.click(await screen.findByTestId('credential-vault-publish'));
    expect(await screen.findByTestId('credential-vault-row-why')).toHaveTextContent('the vault is full');
    expect(publish).toHaveBeenCalledWith('stripe', 'p-1', 'team');
  });

  it.each([
    ['whoever shared it is asked', true],
    ['with nobody to answer, help is asked for', false],
  ])('no access: %s', async (_how, shared) => {
    const request = vi.spyOn(Credential.prototype, 'requestSecretAccess');
    if (shared) request.mockResolvedValue();
    else request.mockRejectedValue(new Error('not received in a conversation'));
    show([ref('A', false)], { ...OPEN, denied: true, account: 'noa@acme.test' });
    expect(await screen.findByTestId('credential-vault-row-why')).toHaveTextContent('noa@acme.test may not read this vault.');
    fireEvent.click(screen.getByTestId('credential-vault-row-request'));
    if (shared) await waitFor(() => expect(screen.getByTestId('credential-vault-row-request')).toHaveTextContent('Requested'));
    else expect((await screen.findByTestId('ask-for-help')).dataset.notes).toContain('so I can fetch Stripe.');
    expect(request).toHaveBeenCalledWith('team');
  });

  it('a vault the project does not declare is named', async () => {
    show([ref('A', false, 'gone')], OPEN);
    expect(await screen.findByTestId('credential-vault-unknown')).toHaveTextContent('goneNot in this project');
  });

  it('no vault: Report when a value is missing, nothing when none is', async () => {
    show([ref('A', false, null)], null);
    fireEvent.click(await screen.findByTestId('credential-vault-report'));
    expect(screen.getByTestId('ask-for-help').dataset.title).toBe('storefront has no secret manager');

    cleanup();
    const { ask, read, view } = show([ref('A', true, null)], null);
    await waitFor(() => expect(read).toHaveBeenCalled());
    expect(view.container.querySelector('section')).toBeNull();
    expect(ask).not.toHaveBeenCalled();
  });
});

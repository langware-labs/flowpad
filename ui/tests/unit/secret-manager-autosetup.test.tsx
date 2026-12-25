import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { credentialsService, SecretScope, type ActiveVault, type CloudLinkState, type ManagerDiscovery, type SecretManagerInfo } from '@sdk';
import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import { TooltipProvider } from '@src/components/ui/tooltip';

const OP = {
  name: 'onepassword',
  title: '1Password',
  fields: [],
  choice_field: 'vault',
};
const GCP = {
  name: 'gcp',
  title: 'Google Secret Manager',
  vendor: 'Google',
  choice_field: 'project',
  fields: [],
  cloud_provider: 'gcp',
};

const found = (over: Partial<ManagerDiscovery>): ManagerDiscovery => ({
  checks: [],
  needs: '',
  name: '',
  config: {},
  choices: [],
  links_cloud: '',
  pick_label: '',
  detail: '',
  ...over,
});

const LINKED: CloudLinkState = { link: { provider: 'gcp', project_id: 'acme-prod' }, default: null, effective: null };
const client = new QueryClient();
const open = (managers: object[], own?: { current: ActiveVault | null }) => {
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue(managers as SecretManagerInfo[]);
  const props = { projectId: 'p-1', onDone: vi.fn(), onCancel: vi.fn(), own };
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <SecretVaultPicker {...props} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return props;
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('SecretVaultPicker — a manager that discovers sets itself up', () => {
  it('everything found: saves the proposed vault and closes, asking nothing', async () => {
    vi.spyOn(credentialsService, 'discoverManager').mockResolvedValue(
      found({ name: 'Project shop', config: { vault: 'Project shop' } }),
    );
    const add = vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([OP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-onepassword'));
    await vi.waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(add).toHaveBeenCalledWith('p-1', 'Project shop', {
      manager: 'onepassword',
      config: { vault: 'Project shop' },
    });
  });

  it('locked: Unlock asks in 1Password, checks again, then saves', async () => {
    vi.spyOn(credentialsService, 'discoverManager')
      .mockResolvedValueOnce(
        found({ needs: 'sign_in', checks: [{ id: 'signin', label: 'Signed in', state: 'signed_out', detail: '' }] }),
      )
      .mockResolvedValueOnce(found({ name: 'Project shop', config: { vault: 'Project shop' } }));
    let approve = () => {};
    const signIn = vi
      .spyOn(credentialsService, 'signInManager')
      .mockReturnValue(new Promise((done) => (approve = () => done({ ok: true, detail: '' }))));
    vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([OP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-onepassword'));
    const button = await screen.findByTestId('secret-discovery-sign-in');
    expect(button.textContent).toBe('Unlock');
    expect(screen.getByTestId('secret-discovery-check-signin').textContent).toContain('1Password accountLocked');
    fireEvent.click(button);
    expect(screen.getByTestId('secret-discovery-check-signin').textContent).toContain('Approve in 1Password');
    approve();
    await vi.waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(signIn).toHaveBeenCalledWith('onepassword');
  });

  it('not installed: offers Install', async () => {
    vi.spyOn(credentialsService, 'discoverManager').mockResolvedValue(
      found({ needs: 'install', checks: [{ id: 'cli', label: '1Password CLI', state: 'missing', detail: '' }] }),
    );
    const install = vi.spyOn(credentialsService, 'installManager').mockResolvedValue({} as never);
    open([OP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-onepassword'));
    fireEvent.click(await screen.findByTestId('secret-discovery-install'));
    await vi.waitFor(() => expect(install).toHaveBeenCalledWith('onepassword'));
  });

  it('no cloud project: the pick becomes the project link', async () => {
    vi.spyOn(credentialsService, 'discoverManager')
      .mockResolvedValueOnce(
        found({
          needs: 'pick',
          links_cloud: 'gcp',
          pick_label: 'Cloud project for shop',
          choices: [{ value: 'acme-prod', label: 'acme-prod', detail: '' }],
        }),
      )
      .mockResolvedValueOnce(found({ name: 'acme-prod', config: { project: 'acme-prod', prefix: 'shop_' } }));
    const link = vi.spyOn(credentialsService, 'setCloudLink').mockResolvedValue(LINKED);
    vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([GCP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-gcp'));
    fireEvent.click(await screen.findByTestId('secret-discovery-choice-acme-prod'));
    fireEvent.click(screen.getByTestId('secret-discovery-use'));
    await vi.waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(link).toHaveBeenCalledWith('p-1', { provider: 'gcp', project_id: 'acme-prod' }, false);
    expect(client.getQueryData(['cloud-link', 'p-1']), 'every row that names it shows it').toBe(LINKED);
  });

  it('a manager that cannot discover keeps its form', async () => {
    vi.spyOn(credentialsService, 'discoverManager').mockResolvedValue(null);
    open([{ name: 'team', title: 'Team', fields: [] }]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-team'));
    expect(await screen.findByTestId('secret-vault-save')).toBeTruthy();
  });
});

describe('SecretVaultPicker — for the project or for me', () => {
  const mine = {
    scope: SecretScope.GLOBAL, name: 'global', manager_title: '1Password', vault: { manager: 'onepassword', config: { vault: 'Private' } },
  } as unknown as ActiveVault;

  it('starts on the project; for me it is kept on this computer and says what it replaces', async () => {
    const look = vi
      .spyOn(credentialsService, 'discoverManager')
      .mockResolvedValue(found({ name: 'Flowpad', config: { vault: 'Flowpad' } }));
    const keep = vi.spyOn(credentialsService, 'setGlobalVault').mockResolvedValue(null);
    const add = vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([OP], { current: mine });

    const where = await screen.findByTestId('secret-vault-saved-for');
    expect(where.dataset.for).toBe('project');
    expect(where.textContent).toContain('Goes into git with the project. Teammates read from it.');
    await screen.findByTestId('secret-manager-option-onepassword');
    fireEvent.click(screen.getByText('Me'));
    expect(where.textContent).toContain('Yours alone, on this computer. It replaces 1Password · Private.');
    fireEvent.click(screen.getByTestId('secret-manager-option-onepassword'));
    await vi.waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(look).toHaveBeenCalledWith('onepassword', null);
    expect(keep).toHaveBeenCalledWith({ manager: 'onepassword', config: { vault: 'Flowpad' } });
    expect(add).not.toHaveBeenCalled();
  });

  it('from a share or a deploy it is the project’s, with nothing to choose', async () => {
    open([OP]);
    await screen.findByTestId('secret-manager-option-onepassword');
    expect(screen.queryByTestId('secret-vault-saved-for')).toBeNull();
  });
});

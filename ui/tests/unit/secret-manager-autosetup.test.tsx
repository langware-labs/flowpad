import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { credentialsService, type ManagerDiscovery, type SecretManagerInfo } from '@sdk';
import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { ProjectCloudProjectCard } from '@src/components/project-home/ProjectCloudProjectCard';

const OP = {
  name: 'onepassword',
  title: '1Password',
  fields: [],
  sign_in_label: 'Open 1Password',
  choice_field: 'vault',
};
const GCP = {
  name: 'gcp',
  title: 'Google Cloud Secret Manager',
  fields: [],
  sign_in_label: 'Sign in with Google',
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

const open = (managers: object[]) => {
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue(managers as SecretManagerInfo[]);
  const props = { projectId: 'p-1', onDone: vi.fn(), onCancel: vi.fn() };
  render(
    <TooltipProvider>
      <SecretVaultPicker {...props} />
    </TooltipProvider>,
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

  it('locked: Open 1Password signs in, checks again, then saves', async () => {
    vi.spyOn(credentialsService, 'discoverManager')
      .mockResolvedValueOnce(
        found({ needs: 'sign_in', checks: [{ id: 'signin', label: 'Signed in', state: 'signed_out', detail: '' }] }),
      )
      .mockResolvedValueOnce(found({ name: 'Project shop', config: { vault: 'Project shop' } }));
    const signIn = vi.spyOn(credentialsService, 'signInManager').mockResolvedValue({} as never);
    vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([OP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-onepassword'));
    const button = await screen.findByTestId('secret-discovery-sign-in');
    expect(button.textContent).toBe('Open 1Password');
    fireEvent.click(button);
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
    const link = vi.spyOn(credentialsService, 'setCloudLink').mockResolvedValue({} as never);
    vi.spyOn(credentialsService, 'addVault').mockResolvedValue({} as never);
    const props = open([GCP]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-gcp'));
    fireEvent.click(await screen.findByTestId('secret-discovery-choice-acme-prod'));
    fireEvent.click(screen.getByTestId('secret-discovery-use'));
    await vi.waitFor(() => expect(props.onDone).toHaveBeenCalled());
    expect(link).toHaveBeenCalledWith('p-1', { provider: 'gcp', project_id: 'acme-prod' });
  });

  it('a manager that cannot discover keeps its form', async () => {
    vi.spyOn(credentialsService, 'discoverManager').mockResolvedValue(null);
    open([{ name: 'team', title: 'Team', fields: [] }]);

    fireEvent.click(await screen.findByTestId('secret-manager-option-team'));
    expect(await screen.findByTestId('secret-vault-save')).toBeTruthy();
  });
});

describe('Cloud project card — the same checks as adding the vault', () => {
  const signedOut = found({
    needs: 'sign_in',
    checks: [
      { id: 'cli', label: 'Google Cloud CLI', state: 'ok', detail: '' },
      { id: 'signin', label: 'Signed in', state: 'signed_out', detail: '' },
    ],
  });
  const listed = found({ needs: 'pick', choices: [{ value: 'acme-prod', label: 'acme-prod', detail: '' }] });

  const card = async () => {
    vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([OP, GCP] as SecretManagerInfo[]);
    vi.spyOn(credentialsService, 'cloudLink').mockResolvedValue({
      link: null,
      default: null,
      effective: null,
    } as never);
    render(
      <TooltipProvider>
        <ProjectCloudProjectCard project={{ id: 'p-1' } as never} />
      </TooltipProvider>,
    );
    fireEvent.click(await screen.findByTestId('project-cloud-trigger'));
  };

  it('signed out: Sign in with Google, then the projects, then Link', async () => {
    vi.spyOn(credentialsService, 'cloudProjects')
      .mockResolvedValueOnce(signedOut)
      .mockResolvedValue(listed);
    const signIn = vi.spyOn(credentialsService, 'signInManager').mockResolvedValue({ ok: true, detail: '' });
    const link = vi
      .spyOn(credentialsService, 'setCloudLink')
      .mockResolvedValue({ link: { provider: 'gcp', project_id: 'acme-prod' } } as never);
    await card();
    expect(screen.getByTestId('project-cloud-card').textContent).toContain('Cloud provider');
    expect(screen.getByTestId('project-cloud-trigger').textContent).toBe('Not set');

    const button = await screen.findByTestId('secret-discovery-sign-in');
    expect(button.textContent).toBe('Sign in with Google');
    fireEvent.click(button);
    await screen.findByTestId('secret-discovery-choice-acme-prod');
    expect(signIn).toHaveBeenCalledWith('gcp');
    expect(screen.queryByTestId('project-cloud-provider-aws')).toBeNull();
    fireEvent.click(screen.getByTestId('project-cloud-link'));
    await vi.waitFor(() =>
      expect(link).toHaveBeenCalledWith('p-1', { provider: 'gcp', project_id: 'acme-prod' }, true),
    );
    await vi.waitFor(() =>
      expect(screen.getByTestId('project-cloud-trigger').textContent).toContain('Google Cloud · acme-prod'),
    );
    expect(screen.getByTestId('project-cloud-trigger').querySelector('[data-testid=cloud-logo-gcp]')).not.toBeNull();
  });

  it('gcloud missing: Install', async () => {
    vi.spyOn(credentialsService, 'cloudProjects').mockResolvedValue(found({
        needs: 'install',
        checks: [{ id: 'cli', label: 'Google Cloud CLI', state: 'missing', detail: '' }],
      }));
    const install = vi.spyOn(credentialsService, 'installManager').mockResolvedValue({ ok: true, detail: '' });
    await card();

    fireEvent.click(await screen.findByTestId('secret-discovery-install'));
    await vi.waitFor(() => expect(install).toHaveBeenCalledWith('gcp'));
  });
});

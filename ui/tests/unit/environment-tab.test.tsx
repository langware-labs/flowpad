/**
 * Credentials › Environment: every variable of every env file in ONE table, with whose file it is in;
 * the file shown is a URL option; a variable is edited, and saved, alone.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CredentialsStatus, Project } from '@sdk';

const h = vi.hoisted(() => ({
  status: null as unknown,
  options: {} as Record<string, string>,
  save: vi.fn(),
  refresh: vi.fn(),
  openDock: vi.fn(),
  openFile: vi.fn(),
}));

vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  credentialsService: { save: h.save },
}));
vi.mock('@src/components/credentials/use-credentials', () => ({
  credentialDeploymentId: () => null,
  useCredentialsStatus: () => ({ data: h.status }),
  useRefreshCredentials: () => h.refresh,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: { openDock: h.openDock, openFile: h.openFile },
    currentDock: { options: h.options, withOption: (key: string, value: string | null) => ({ [key]: value }) },
  }),
}));

import { EnvironmentTab } from '@src/components/credentials-view/EnvironmentTab';

const file = (scope: 'user' | 'project', path: string, keys: string[]) => ({
  scope, project_id: scope === 'project' ? 'p1' : null, path, exists: true, blocked: false, block_code: null,
  block_reason: null, environment: 'development', detected: keys.map((key, i) => ({ key, line: i + 1 })),
});
const STATUS = {
  project_id: 'p1', environment: 'development', vault_enabled: true, credentials: [],
  files: [file('user', '/h/.env.local', ['HOME_KEY']), file('project', '/p/.env.local', ['QA_A', 'QA_B'])],
} as unknown as CredentialsStatus;
const PROJECT = { id: 'p1', name: 'storefront' } as Project;
const row = (key: string) => screen.getByTestId(`environment-variable-${key}`).textContent;

describe('EnvironmentTab', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    h.options = {};
  });

  it('lists every variable once, with whose file it is in, and opens a variable at its line', async () => {
    h.status = STATUS;
    render(<EnvironmentTab project={PROJECT} />);

    expect(screen.getAllByText('Environment variables')).toHaveLength(1);
    expect(row('QA_B')).toContain('storefront');
    expect(row('HOME_KEY')).toContain('Me');
    await userEvent.click(screen.getByRole('button', { name: 'Open QA_B in .env.local at line 2' }));
    expect(h.openFile).toHaveBeenCalledWith('/p/.env.local', { line: 2 });
  });

  it('shows the one file the URL names', () => {
    h.status = STATUS;
    h.options = { file: '/h/.env.local' };
    render(<EnvironmentTab project={PROJECT} />);

    expect(row('HOME_KEY')).toContain('Me');
    expect(screen.queryByTestId('environment-variable-QA_A')).toBeNull();
  });

  it('saves one variable from its Edit — its value and the details touched — and a new one to the file shown', async () => {
    h.status = STATUS;
    h.save.mockResolvedValue({});
    render(<EnvironmentTab project={PROJECT} />);

    await userEvent.click(screen.getByRole('button', { name: 'Edit QA_A' }));
    await userEvent.type(screen.getByLabelText('Value'), 'new-value');
    await userEvent.type(screen.getByLabelText('Label'), 'Account token');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(h.refresh).toHaveBeenCalledTimes(1));
    expect(h.save).toHaveBeenCalledTimes(1);
    expect(h.save.mock.calls[0][0]).toMatchObject({
      scope: 'project', project_id: 'p1', auto_declare: true,
      manifest: { name: '', vars: { QA_A: { label: 'Account token' } } }, values: { QA_A: 'new-value' },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Add variable' }));
    await userEvent.type(screen.getByLabelText('New variable name'), 'NEW_KEY');
    await userEvent.type(screen.getByLabelText('New variable value'), 'new-secret{Enter}');

    await waitFor(() => expect(h.save).toHaveBeenCalledTimes(2));
    expect(h.save.mock.calls[1][0]).toMatchObject({
      scope: 'project', manifest: { name: '', vars: { NEW_KEY: {} } }, values: { NEW_KEY: 'new-secret' },
    });
  });
});
